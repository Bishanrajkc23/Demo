import os
import uuid
import requests
import streamlit as st

RASA_URL = os.getenv("RASA_URL", "http://rasa:5005/webhooks/rest/webhook")


st.set_page_config(page_title="QuakeGuard", page_icon="🌍", layout="centered")

st.markdown(
    """
    <style>
      /* Make the app feel less like a spreadsheet */
      .block-container { padding-top: 1.25rem; max-width: 860px; }
      .stChatMessage { padding: 0.15rem 0; }
      .stChatMessage [data-testid="stMarkdownContainer"] { line-height: 1.45; }
      .qg-card {
        border: 1px solid rgba(120,120,120,0.25);
        border-radius: 16px;
        padding: 14px 16px;
        background: rgba(255,255,255,0.04);
      }
      .qg-sub {
        opacity: 0.8;
        font-size: 0.95rem;
        margin-top: -6px;
      }
      /* Button looks nicer */
      div.stButton > button {
        border-radius: 12px;
        padding: 0.5rem 0.8rem;
      }
      /* Sidebar tidying */
      section[data-testid="stSidebar"] .block-container { padding-top: 1rem; }
      code { font-size: 0.9em; }
    </style>
    """,
    unsafe_allow_html=True,
)


def _new_sender_id() -> str:
    return f"web-user-{uuid.uuid4().hex[:10]}"


if "messages" not in st.session_state:
    st.session_state.messages = []

if "sender_id" not in st.session_state:
    st.session_state.sender_id = _new_sender_id()


def send(text: str):
    text = (text or "").strip()
    if not text:
        return []
    r = requests.post(
        RASA_URL,
        json={"sender": st.session_state.sender_id, "message": text},
        timeout=20,
    )
    r.raise_for_status()
    return r.json()


def reset_chat():
    # Clear UI chat
    st.session_state.messages = []
    # New sender id = new tracker (fresh conversation)
    st.session_state.sender_id = _new_sender_id()

    # Optional: try to reset bot state too (safe if ignored)
    try:
        requests.post(
            RASA_URL,
            json={"sender": st.session_state.sender_id, "message": "/restart"},
            timeout=5,
        )
    except Exception:
        pass

    st.rerun()


with st.sidebar:
    st.markdown("## QuakeGuard")
    st.caption("Earthquake guidance chatbot (Rasa + Streamlit).")
    st.markdown("---")
    st.markdown("**Quick use**")
    st.markdown(
        """
- Type **1–6** to pick a menu option  
- Answer the current question  
- Use **Reset chat** to start fresh
        """.strip()
    )
    st.markdown("---")
    st.markdown("**Session**")
    st.code(st.session_state.sender_id, language="text")
    st.caption("New session id = new Rasa tracker.")


c1, c2 = st.columns([5, 1])
with c1:
    st.markdown(
        """
        <div class="qg-card">
          <div style="font-size:1.35rem; font-weight:700;">🌍 QuakeGuard</div>
          <div class="qg-sub">Earthquake Assistance</div>
        </div>
        """,
        unsafe_allow_html=True,
    )

with c2:
    st.write("")  # spacing
    if st.button("Reset", use_container_width=True, help="Clear chat and start a new session"):
        reset_chat()

st.write("")  # breathing room


if not st.session_state.messages:
    # Starter hint message (only when empty)
    with st.chat_message("assistant"):
        st.markdown("Hi. I’m QuakeGuard.\n\nReply with **1–6** to start.")

for m in st.session_state.messages:
    with st.chat_message(m["role"]):
        st.markdown(m["content"])


user_input = st.chat_input("Type 1–6, or answer the current question...")

if user_input is not None:
    user_input = user_input.strip()
    if user_input:
        st.session_state.messages.append({"role": "user", "content": user_input})

        try:
            responses = send(user_input)
        except Exception:
            responses = [{"text": "Network error talking to Rasa. Check Docker logs."}]

        for r in responses:
            if r.get("text"):
                st.session_state.messages.append({"role": "assistant", "content": r["text"]})

        st.rerun()

