import json
import uuid
from typing import Annotated

import pandas as pd
import streamlit as st
from dotenv import load_dotenv
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode, tools_condition
from langgraph.types import interrupt, Command
from typing_extensions import TypedDict

from llm import get_llm

load_dotenv()

st.set_page_config(page_title="Imtiaz Superstore AI Assistant", layout="wide")
st.title("🛒 Imtiaz Superstore AI Assistant")

# ── Session state ─────────────────────────────────────────────────────────────
if "state" not in st.session_state:
    st.session_state.state = {
        "messages":  [],          # UI history only
        "cart":      [],
        "thread_id": str(uuid.uuid4()),
    }

S = st.session_state.state

# ── Load data ─────────────────────────────────────────────────────────────────
@st.cache_data
def load_data():
    products = pd.read_excel("imtiaz_superstore_products.xlsx")
    with open("users_data.json") as f:
        users = json.load(f)["users"]
    return products, users

products_df, users_data = load_data()

# ── System prompt ─────────────────────────────────────────────────────────────
SYSTEM_PROMPT = """
You are a helpful AI assistant for Imtiaz Superstore — a Pakistani retail chain.

CART RULES (follow EXACTLY):

1. add_to_cart — call ONLY when the CURRENT user message is an explicit add request
   ("add X", "buy X", "I want X", "purchase X"). The system will pause for human
   approval automatically — do NOT mention approval in your reply, just call the
   tool. The tool result will tell you whether it was added or rejected.

2. NEVER call add_to_cart for "show my cart" / "view cart" / "what's in my cart" —
   call view_cart instead.

3. ONE cart-related tool per turn. No parallel cart tools.

4. remove_from_cart — call IMMEDIATELY on "remove X" / "delete X". No confirmation.

5. For checkout, respond with exactly SHOW_CHECKOUT only when the user explicitly
   says "checkout" / "place order" / "proceed to checkout". A bare "yes" is NOT checkout.

Other tools: get_product_info (returns PRODUCTS_TABLE), get_user_data, calculate_final_price.

Be concise. Match the user's language (Urdu/English). Prices in PKR.
"""

# ── Cart helper ───────────────────────────────────────────────────────────────
def cart_total() -> float:
    return sum(i["unit_price_pkr"] * i["quantity"] for i in S["cart"])

# ── Tools ─────────────────────────────────────────────────────────────────────
@tool
def get_product_info(
    product_name: str = None, product_id: str = None, brand: str = None,
    category: str = None, sub_category: str = None,
    min_price: float = None, max_price: float = None, tags: str = None,
) -> str:
    """Search products using dynamic filters."""
    df = products_df.copy()
    def tc(v): return v.title() if isinstance(v, str) else v

    if product_name: df = df[df["product_name"].str.lower() == product_name.lower()]
    if product_id:   df = df[df["product_id"] == product_id]
    if brand:        df = df[df["brand"] == tc(brand)]
    if category:     df = df[df["category"] == tc(category)]
    if sub_category: df = df[df["sub_category"] == tc(sub_category)]
    if min_price is not None: df = df[df["price_pkr"] >= min_price]
    if max_price is not None: df = df[df["price_pkr"] <= max_price]
    if tags:         df = df[df["tags"].str.contains(tags, case=False, na=False)]

    if df.empty:
        return "No products match the given criteria."

    cols = {
        "product_id": "ID", "product_name": "Product Name", "brand": "Brand",
        "category": "Category", "sub_category": "Subcategory",
        "price_pkr": "Price (PKR)", "stock": "Stock",
        "discount_percent": "Discount %", "halal_certified": "Halal",
        "organic": "Organic", "imported": "Imported", "tags": "Tags",
        "popularity_score": "Popularity", "rating": "Rating",
    }
    return "PRODUCTS_TABLE\n" + df[list(cols)].rename(columns=cols).to_csv(index=False)


@tool
def get_user_data(user_id: str) -> str:
    """Retrieve user profile including loyalty points, tier, and purchase history."""
    user = next((u for u in users_data if u["user_id"] == user_id), None)
    if not user:
        return json.dumps({"error": "User not found."})
    return json.dumps(user, indent=2)


@tool
def calculate_final_price(price: float, loyalty_points: int) -> str:
    """Calculate final price after redeeming loyalty points (1 pt = 1 PKR)."""
    discount = min(price, loyalty_points)
    return f"Discount applied: {int(discount)} PKR. Final price: {int(price - discount)} PKR."


@tool
def add_to_cart(product_id: str, quantity: int = 1) -> str:
    """
    Add a product to the cart. Pauses for human approval via LangGraph interrupt.
    """
    row = products_df[products_df["product_id"] == product_id]
    if row.empty:
        return f"Product {product_id} not found."

    product = row.iloc[0]
    if int(product["stock"]) < quantity:
        return f"Only {int(product['stock'])} unit(s) in stock."

    staged = {
        "product_id":     str(product_id),
        "product_name":   str(product["product_name"]),
        "brand":          str(product["brand"]),
        "quantity":       int(quantity),
        "unit_price_pkr": float(product["price_pkr"]),
    }

    # 🚦 HITL: pause graph here. UI reads this payload and shows approval card.
    # Execution resumes when Streamlit calls invoke(Command(resume=...)).
    decision = interrupt({
        "type": "approval_required",
        "action": "add_to_cart",
        "item": staged,
    })

    # decision = "approve" | "reject"
    if decision == "approve":
        S["cart"].append(staged)
        return (f"Added {staged['product_name']} x{staged['quantity']} to cart. "
                f"Cart total: PKR {cart_total():,.0f}")
    return f"User declined to add {staged['product_name']}."


@tool
def view_cart() -> str:
    """Show the current cart contents and total."""
    if not S["cart"]:
        return "Your cart is empty."
    lines = ["Current cart:"]
    for i, item in enumerate(S["cart"], 1):
        subtotal = item["unit_price_pkr"] * item["quantity"]
        lines.append(
            f"  {i}. {item['product_name']} ({item['product_id']}) "
            f"x{item['quantity']} — PKR {subtotal:,.0f}"
        )
    lines.append(f"Total: PKR {cart_total():,.0f}")
    return "\n".join(lines)


@tool
def remove_from_cart(product_id: str) -> str:
    """Remove a product from the cart by product_id. No approval needed."""
    before = len(S["cart"])
    S["cart"] = [i for i in S["cart"] if i["product_id"] != product_id]
    if len(S["cart"]) < before:
        return f"Removed {product_id} from cart. Cart total: PKR {cart_total():,.0f}"
    return f"Product {product_id} was not in the cart."


# ── LangGraph ─────────────────────────────────────────────────────────────────
class AgentState(TypedDict):
    messages: Annotated[list, add_messages]

TOOLS = [get_product_info, get_user_data, calculate_final_price,
         add_to_cart, view_cart, remove_from_cart]

tool_node = ToolNode(TOOLS)
llm = get_llm()
llm_with_tools = llm.bind_tools(TOOLS)

def call_llm(state: AgentState):
    messages = state["messages"]
    if not messages or not isinstance(messages[0], SystemMessage):
        messages = [SystemMessage(content=SYSTEM_PROMPT)] + messages
    return {"messages": [llm_with_tools.invoke(messages)]}


# 🔑 CRITICAL: cache the compiled graph so the checkpointer survives reruns
@st.cache_resource
def build_agent():
    g = StateGraph(AgentState)
    g.add_node("llm", call_llm)
    g.add_node("tools", tool_node)
    g.add_edge(START, "llm")
    g.add_conditional_edges("llm", tools_condition)
    g.add_edge("tools", "llm")
    return g.compile(checkpointer=InMemorySaver())

agent = build_agent()

def graph_config():
    return {"configurable": {"thread_id": S["thread_id"]}}


# ── HITL helpers ──────────────────────────────────────────────────────────────
def get_pending_interrupt():
    """Return the interrupt payload if the graph is paused, else None."""
    try:
        snapshot = agent.get_state(graph_config())
    except Exception:
        return None
    for task in snapshot.tasks:
        for it in getattr(task, "interrupts", ()) or ():
            val = getattr(it, "value", it)
            if isinstance(val, dict):
                return val
    return None


def finalize_ai_response(result):
    """Pull the last AIMessage from a graph result and push to UI history."""
    msgs = result.get("messages", []) if isinstance(result, dict) else []
    if not msgs:
        return
    ai_msg = msgs[-1]
    content = ai_msg.content if isinstance(ai_msg, AIMessage) else str(ai_msg)
    if not content:
        return
    if content.strip() == "SHOW_CHECKOUT":
        content = f"🧾 Checkout Total: PKR {cart_total():,.0f}"
    S["messages"].append(AIMessage(content=content))


# ── Chat UI ───────────────────────────────────────────────────────────────────
# Display history
for msg in S["messages"]:
    if isinstance(msg, HumanMessage):
        with st.chat_message("user"):
            st.markdown(msg.content)
    elif isinstance(msg, AIMessage):
        with st.chat_message("assistant"):
            st.markdown(msg.content)

# Check for pending approval BEFORE rendering the input box
pending = get_pending_interrupt()

user_input = st.chat_input(
    "Ask anything or add products to cart..."
    if not pending else "Resolve the pending approval first…",
    disabled=pending is not None,
)


# ── Handle new user input ─────────────────────────────────────────────────────
if user_input and not pending:
    S["messages"].append(HumanMessage(content=user_input))

    result = agent.invoke(
        {"messages": [HumanMessage(content=user_input)]},
        config=graph_config(),
    )

    # If the graph paused at an interrupt, defer to the approval UI.
    interrupted = (
        isinstance(result, dict) and "__interrupt__" in result
    ) or get_pending_interrupt() is not None

    if not interrupted:
        finalize_ai_response(result)

    st.rerun()


# ── Approval UI (LangGraph HITL) ──────────────────────────────────────────────
if pending:
    item = pending.get("item", {})

    with st.chat_message("assistant"):
        st.markdown(
            f"""
            ### 🛒 Approval Required
            **{item.get('product_name','?')}** ({item.get('product_id','?')})  
            Quantity: {item.get('quantity', 1)}  
            Price: PKR {item.get('unit_price_pkr', 0) * item.get('quantity', 1):,.0f}
            """
        )

        col1, col2 = st.columns(2)

        with col1:
            if st.button("✅ Approve", key=f"approve_{item.get('product_id')}"):
                result = agent.invoke(
                    Command(resume="approve"),
                    config=graph_config(),
                )
                interrupted = (
                    isinstance(result, dict) and "__interrupt__" in result
                ) or get_pending_interrupt() is not None
                if not interrupted:
                    finalize_ai_response(result)
                st.rerun()

        with col2:
            if st.button("❌ Reject", key=f"reject_{item.get('product_id')}"):
                result = agent.invoke(
                    Command(resume="reject"),
                    config=graph_config(),
                )
                interrupted = (
                    isinstance(result, dict) and "__interrupt__" in result
                ) or get_pending_interrupt() is not None
                if not interrupted:
                    finalize_ai_response(result)
                st.rerun()


# ── Sidebar cart ──────────────────────────────────────────────────────────────
with st.sidebar:
    st.header("🛍️ Cart")
    if not S["cart"]:
        st.write("Cart is empty")
    else:
        for item in S["cart"]:
            st.write(
                f"{item['product_name']} x{item['quantity']} "
                f"- PKR {item['unit_price_pkr'] * item['quantity']:,.0f}"
            )
        st.markdown("---")
        st.write(f"**Total: PKR {cart_total():,.0f}**")