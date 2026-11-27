"""Streamlit 应用：OMA 知识库问答助手。

两页：智能问答（流式 Agent Loop + 引用核查）、知识浏览（主题/原文，不调模型）。
运行：streamlit run app.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent))

from kb.config import get_settings
from kb.knowledge_service import KnowledgeService
from kb.oma_client import OMAError, OMAClient
from kb.provision import ensure_agent, ensure_environment, resolve_agent_id_version, resolve_environment_id
from kb.session_loop import run_turn
from kb.store import SpaceStore
from scripts.register_agent import ANALYST_SYSTEM

SPACES = ["oma-docs", "assessment"]  # 默认 oma-docs（完整产品库）

_CSS = """
<style>
/* ===== 字体 ===== */
html, body, [class*="css"] {
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", Roboto, "Helvetica Neue", Arial, sans-serif;
  -webkit-font-smoothing: antialiased;
}
code, pre, .mono { font-family: "SF Mono", "JetBrains Mono", Menlo, Consolas, monospace; }

/* ===== 主区域 ===== */
.block-container { padding: 2rem 2.5rem 3.5rem; max-width: 1080px; }
[data-testid="stMarkdownContainer"] p, [data-testid="stMarkdownContainer"] li { line-height: 1.8; color: #334155; }

/* ===== 标题层级 ===== */
h1 { font-size: 1.7rem; font-weight: 700; color: #1e293b; border-bottom: 3px solid #4f46e5;
     padding-bottom: .5rem; margin-bottom: 1.2rem; letter-spacing: .3px; }
h2 { font-size: 1.3rem; font-weight: 600; color: #334155; margin-top: 1.6rem; }
h3 { font-size: 1.1rem; font-weight: 600; color: #475569; }
strong { color: #1e293b; }

/* ===== 侧边栏 ===== */
[data-testid="stSidebar"] { background: #f8fafc; border-right: 1px solid #e2e8f0; }
[data-testid="stSidebarContent"] { padding-top: 1.4rem; padding-bottom: 1.4rem; }
[data-testid="stSidebar"] hr { border-color: #e2e8f0; margin: .8rem 0; }
.sb-brand { background: linear-gradient(135deg, #4f46e5 0%, #7c3aed 100%); color: #fff;
            border-radius: 12px; padding: 14px 16px; margin-bottom: 14px; box-shadow: 0 4px 12px rgba(79,70,229,.22); }
.sb-brand .t { font-size: 1.12rem; font-weight: 700; letter-spacing: .3px; }
.sb-brand .s { font-size: .8rem; opacity: .92; margin-top: 2px; }
.mode-badge { display:inline-block; padding:2px 10px; border-radius:10px; font-size:.78rem; font-weight:600; }
.mode-local { background:#e6f4ea; color:#1e7e34; }
.mode-oma { background:#e8f0fe; color:#1967d2; }
[data-testid="stSidebar"] label { font-weight: 600; color: #475569; font-size: .82rem; }

/* ===== Metric 卡 ===== */
[data-testid="stMetric"] { background:#fff; border:1px solid #e2e8f0; border-radius:10px;
                           padding:10px 14px; box-shadow:0 1px 3px rgba(15,23,42,.06); }
[data-testid="stMetricValue"] { color:#4f46e5; font-weight:700; }

/* ===== 聊天气泡 ===== */
[data-testid="stChatMessage"] { border-radius:12px; padding:14px 16px; margin-bottom:.6rem;
                                border:1px solid #e9ecef; box-shadow:0 1px 2px rgba(15,23,42,.04); }

/* ===== 按钮 ===== */
.stButton > button, [data-testid="stButton"] button {
  border-radius:8px; border:1px solid #4f46e5; color:#4f46e5; background:#fff; font-weight:600;
  transition: all .15s ease;
}
.stButton > button:hover, [data-testid="stButton"] button:hover {
  background:#4f46e5; color:#fff; border-color:#4f46e5;
}

/* ===== 折叠器 / selectbox / 输入 ===== */
.stExpander, details { border:1px solid #e2e8f0 !important; border-radius:10px !important; background:#fff; }
summary, [data-testid="stExpander"] summary { font-weight:600; color:#334155; }
[data-testid="stSelectbox"] > div > div { border-radius:8px; border-color:#e2e8f0; }

/* ===== 行内代码 / 原文框 ===== */
code { background:#f1f5f9; color:#4f46e5; padding:1px 6px; border-radius:5px; font-size:.85em; }
pre { border-radius:10px; }
/* 正文引用：小号上标（DeepSeek 风格），靛蓝、不显大 */
.cite-sup { font-size:.62em; color:#4f46e5; font-weight:700; vertical-align:super; margin:0 1px;
            padding:0 2px; border-radius:3px; background:#eef2ff; cursor:pointer; }
/* 浏览页徽章 */
.badge-ver { background:#e8f0fe; color:#1967d2; padding:1px 6px; border-radius:4px; font-size:.72em; font-weight:600; }
.badge-unk { background:#fef3c7; color:#92400e; padding:1px 6px; border-radius:4px; font-size:.72em; font-weight:600; }
.badge-conf { background:#fde8e8; color:#c5221f; padding:1px 6px; border-radius:4px; font-size:.72em; font-weight:600; }
.evidence-box { background:#0f172a; color:#e2e8f0; border-radius:10px; padding:14px 16px;
                font-family:"SF Mono",Menlo,Consolas,monospace; font-size:.82rem; line-height:1.7;
                border:1px solid #1e293b; }

/* ===== 警告/提示 ===== */
[data-testid="stAlert"] { border-radius:10px; }

/* ===== 分隔线 ===== */
hr { border-color:#e2e8f0; margin:1.4rem 0; }
</style>
"""


def _settings():
    return get_settings()


def _store(space: str):
    return SpaceStore(space, _settings().kb_root_abs)


@st.cache_resource(show_spinner=False)
def _oma():
    s = _settings()
    return OMAClient(s) if s.has_credentials() else None


def _ensure_agent(oma: OMAClient, space: str):
    s = _settings()
    ks = KnowledgeService(_store(space))
    env = ensure_environment(oma, s)
    agent = ensure_agent(oma, s, name="kb-analyst", system=ANALYST_SYSTEM, tools=ks.agent_tools(),
                         description="OMA KB Assistant 产品问答分析师")
    return resolve_environment_id(env), resolve_agent_id_version(agent)


def _snapshot_info(ks: KnowledgeService) -> dict:
    store = ks.store
    sid = store.read_current()
    if not sid:
        return {"snapshot": None}
    return {
        "snapshot": sid,
        "claims": len(ks.store.read_claims()),
        "topics": len(ks.store.read_topics()),
        "evidence": len(ks.store.read_evidence()),
    }


def _render_sidebar():
    st.sidebar.markdown(
        '<div class="sb-brand"><div class="t">📚 OMA 知识库问答助手</div>'
        '<div class="s">LLM Wiki · 带原文引用的产品问答</div></div>',
        unsafe_allow_html=True,
    )


# ---- 浏览页 ----
def page_browse(space: str):
    st.header("🗂️ 知识浏览")
    settings = _settings()
    store = _store(space)
    ks = KnowledgeService(store)

    info = _snapshot_info(ks)
    if not info["snapshot"]:
        st.warning(f"空间 **{space}** 无有效快照，请先运行：\n\n`python -m scripts.build --space {space} --source ... --compile`")
        return

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("快照", info["snapshot"])
    c2.metric("主题", info["topics"])
    c3.metric("事实", info["claims"])
    c4.metric("证据", info["evidence"])
    st.caption(f"模型：{settings.llm_model_for('builder')}　·　知识库不调用模型，纯本地读取")

    topics = store.read_topics()
    if not topics:
        st.info("无主题。")
        return

    st.subheader("选择主题")
    titles = [t["title"] for t in topics]
    choice = st.selectbox("主题", titles, label_visibility="collapsed")
    topic = next((t for t in topics if t["title"] == choice), None)
    if not topic:
        return
    _render_topic_friendly(ks, topic)


def _render_topic_friendly(ks: KnowledgeService, topic: dict):
    """用户友好的主题渲染：像 Wiki 文章。unknown 也显示（LLM 会用到）但无证据不挂 [n]。
    [n] 可点击跳转到底部参考资料（JS 展开+滚动）。"""
    ks._load()
    claims_by_id = ks._claim_by_id()
    ev_by_id = ks._ev_by_id()
    store = ks.store
    topics = ks._topics or []

    st.markdown(f"## {topic['title']}")
    if topic.get("aliases"):
        st.caption("🔍 别名：" + " · ".join(topic["aliases"]))
    if topic.get("related_topic_ids"):
        rel = [next((t.title for t in topics if t.topic_id == rid), rid) for rid in topic["related_topic_ids"]]
        st.caption("🔗 相关主题：" + " · ".join(rel))
    st.divider()

    fn_counter = [0]
    eid_to_fn: dict[str, int] = {}

    def fn_for(eid: str) -> int:
        if eid not in eid_to_fn:
            fn_counter[0] += 1
            eid_to_fn[eid] = fn_counter[0]
        return eid_to_fn[eid]

    def render_claims(claim_ids: list[str]):
        for cid in claim_ids:
            c = claims_by_id.get(cid)
            if not c:
                continue
            fns = [fn_for(eid) for eid in c.evidence_ids if eid in ev_by_id]
            sup = "".join(f'<a href="#ref-{n}" class="cite-sup" data-ref="{n}">{n}</a>' for n in fns)
            st.markdown(f"- {c.text} {sup}", unsafe_allow_html=True)

    summary_ids = topic.get("summary_claim_ids", [])
    if summary_ids:
        st.markdown("### 概述")
        render_claims(summary_ids)
    for sec in topic.get("sections", []):
        st.markdown(f"### {sec['heading']}")
        render_claims(sec.get("claim_ids", []))

    refs = sorted(eid_to_fn.items(), key=lambda x: x[1])
    if refs:
        st.divider()
        st.markdown("### 📚 参考资料")
        for eid, n in refs:
            e = ev_by_id[eid]
            src = store.read_source(e.source_id) or {}
            st.markdown(f'<a id="ref-{n}"></a>', unsafe_allow_html=True)
            with st.expander(f"[{n}] 《{src.get('title','')}》 · {e.section} · 行 {e.start_line}-{e.end_line}", expanded=False):
                st.text(e.quote or "")


# ---- 问答页 ----
def page_ask(space: str):
    st.header("💬 智能问答")
    settings = _settings()
    use_local = settings.has_llm()
    if not use_local and not settings.has_credentials():
        st.error("缺少凭据：请在 `.env` 填写 `LLM_*`（Local First，推荐）或 `OMA_*` 后重启。")
        return

    mode_label = "Local First LLM" if use_local else "OMA brain mode"
    badge_cls = "mode-local" if use_local else "mode-oma"
    st.sidebar.markdown(f'<span class="mode-badge {badge_cls}">{mode_label}</span>', unsafe_allow_html=True)
    st.sidebar.caption(f"Analyst 模型：{settings.llm_model_for('analyst') if use_local else settings.oma_model_id}")

    store = _store(space)
    ks = KnowledgeService(store)
    info = _snapshot_info(ks)
    if not info["snapshot"]:
        st.warning(f"空间 **{space}** 无快照，请先 `build --compile`。")
        return
    st.caption(f"快照 {info['snapshot']}　·　{info['topics']} 主题 / {info['claims']} 事实 / {info['evidence']} 证据")

    oma = env_id = agent_id = agent_version = None
    if not use_local:
        oma = _oma()
        if oma is None:
            st.error("无法创建 OMA 客户端，检查 .env。")
            return
        try:
            env_id, (agent_id, agent_version) = _ensure_agent(oma, space)
        except OMAError as exc:
            st.error(f"Agent/Environment 准备失败：{exc}")
            return

    ss = st.session_state
    ss.setdefault("history", [])
    ss.setdefault("session_id", None)
    ss.setdefault("llm_history", [])
    ss.setdefault("conversation_id", None)

    c1, c2 = st.sidebar.columns(2)
    if c1.button("🆕 新对话", use_container_width=True):
        ss.history = []
        ss.session_id = None
        ss.llm_history = []
        ss.conversation_id = None
    c2.caption(f"已 {len(ss.history)} 轮")

    for h in ss.history:
        with st.chat_message("user"):
            st.markdown(h["question"])
        with st.chat_message("assistant"):
            display, footnotes = ks.footnotes_for(h["answer"])
            st.markdown(display, unsafe_allow_html=True)
            _render_footnotes(footnotes)

    question = st.chat_input("输入你的问题，例如：我用 V1，报告去哪下载？")
    if question:
        with st.chat_message("user"):
            st.markdown(question)
        with st.chat_message("assistant"):
            from kb.citations import verify_citations
            if use_local:
                from kb.llm_client import LLMClient
                from kb.agent_loop import run_agent_turn_stream
                holder: dict = {}
                llm = LLMClient(settings, model_role="analyst")
                placeholder = st.empty()
                with st.spinner("检索知识库…"):
                    raw = placeholder.write_stream(run_agent_turn_stream(llm, ks, question, holder=holder, history=ss.llm_history))
                llm.close()
                turn = holder.get("result")
                answer = turn.text if turn and turn.text else raw
            else:
                with st.spinner("检索与回答…"):
                    turn = _answer_oma(settings, ks, oma, question, ss, env_id, agent_id, agent_version, space)
                answer = turn.text
            display, footnotes = ks.footnotes_for(answer)
            if use_local:
                placeholder.markdown(display, unsafe_allow_html=True)  # 用脚注版替换流式时的原始 [Exxx]
            else:
                st.markdown(display, unsafe_allow_html=True)
            _render_footnotes(footnotes)
            # 引用核验仅留内部记录，不对用户显示红绿
            cite = verify_citations(answer, [c.result or "" for c in (turn.tool_calls if turn else [])])
            st.caption(f"⏱ {turn.elapsed if turn else '?'}s")
            # 工具轨迹不展示给用户（开发向），但写入对话日志便于 debug
            tool_trace = [{"name": c.name, "input": c.input, "output_len": len(c.result or "")} for c in (turn.tool_calls if turn else [])]
            # 对话日志：新对话则建文件，每轮追加（含工具轨迹、引用、脚注）
            if ss.get("conversation_id") is None:
                from kb import conversation_log
                ss.conversation_id = conversation_log.start(space, settings.kb_root_abs, {
                    "snapshot": info["snapshot"], "model": settings.llm_model_for("analyst") if use_local else settings.oma_model_id,
                })
            from kb import conversation_log
            conversation_log.append(space, settings.kb_root_abs, ss.conversation_id, {
                "question": question, "answer": answer, "elapsed": turn.elapsed if turn else 0,
                "tool_trace": tool_trace, "citations": cite, "footnotes": footnotes,
            })
            ss.history.append({
                "question": question, "answer": answer, "tool_trace": tool_trace,
            })


def _render_footnotes(footnotes: list[dict]):
    """脚注式引用：底部列出 [n]《文档名》·小节·行号，点击「查看原文」展开摘录。
    每条带 id="ref-{n}" 锚点，供正文 [n] 上标点击跳转。"""
    if not footnotes:
        return
    with st.expander(f"📖 引用来源（{len(footnotes)} 条）", expanded=False):
        for fn in footnotes:
            st.markdown(f'<a id="ref-{fn["n"]}"></a>', unsafe_allow_html=True)
            if fn.get("found"):
                st.markdown(f"**[{fn['n']}]** 《{fn['title']}》 · {fn['section']} · 行 {fn['lines']}")
                with st.expander("查看原文", expanded=False):
                    st.text(fn.get("quote", ""))
            else:
                st.markdown(f"**[{fn['n']}]** ⚠ 出处未找到")


def _answer_oma(settings, ks, oma, question, ss, env_id, agent_id, agent_version, space):
    dispatcher = ks.as_dispatcher()
    if not ss.session_id:
        sess = oma.create_session(agent_id=agent_id, environment_id=env_id, agent_version=agent_version,
                                  title=f"app {space}", metadata={"space": space})
        ss.session_id = sess.get("id") or sess.get("session_id")
    return run_turn(oma, session_id=ss.session_id, user_text=question, tool_handler=dispatcher)


def main():
    st.set_page_config(page_title="OMA 知识库问答助手", page_icon="📚", layout="wide",
                       initial_sidebar_state="expanded")
    st.markdown(_CSS, unsafe_allow_html=True)
    _render_sidebar()
    page = st.sidebar.radio("页面", ["💬 智能问答", "🗂️ 知识浏览"], label_visibility="collapsed")
    space = st.sidebar.selectbox("空间", SPACES, key="space")  # 全局共用，切换页面不重置
    if "浏览" in page:
        page_browse(space)
    else:
        page_ask(space)

    # JS：点击正文 [n] 上标 → 自动展开底部折叠器并滚动到对应参考条目
    # 用 components.html(iframe) 通过 window.parent.document 访问主页面 DOM
    import streamlit.components.v1 as _components
    _components.html("""
    <script>
    (function(){
      var doc = window.parent.document;
      function bind(){
        doc.querySelectorAll('a.cite-sup').forEach(function(el){
          if(el.dataset.bound) return;
          el.dataset.bound='1'; el.style.cursor='pointer';
          el.addEventListener('click', function(e){
            e.preventDefault();
            var n=el.getAttribute('data-ref');
            var t=doc.getElementById('ref-'+n);
            if(t){
              var d=t.closest('details');
              if(d) d.setAttribute('open','');
              t.scrollIntoView({behavior:'smooth',block:'center'});
            }
          });
        });
      }
      bind();
      setTimeout(bind, 500);
      setTimeout(bind, 1500);  // 流式内容延迟加载后重新绑定
    })();
    </script>
    """, height=0)


if __name__ == "__main__":
    main()
