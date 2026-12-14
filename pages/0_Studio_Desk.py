"""Mobile home for Silver Screen. Opening it cannot queue a paid action."""
import os

import streamlit as st

from silver_screen import runtime, studio_desk

st.html("""
<section style="padding:22px 24px;border-radius:16px;background:#142132;color:#f8f4ed">
  <div style="font:650 11px/1.5 system-ui;letter-spacing:2px;color:#efbb70">SILVER SCREEN</div>
  <h1 style="color:inherit;letter-spacing:-.05em;padding:6px 0;font-size:2.1rem">Studio desk</h1>
  <div style="color:#cfdae6;font-size:14px">Your productions, saved footage and editing tools</div>
</section>""")

dance = "pages/0_Dance_Studio.py"
if os.getenv("SILVER_SCREEN_HTTP_RENDER_PREVIEW") == "1":
    current = list(studio_desk.session_clips(st.session_state))
    if current:
        st.subheader("Open in this session")
        st.caption("Check status or play an existing render. No new job starts.")
        for label, job in current:
            st.markdown(f"[{label} · {job[-6:]} ↗](/renders/{job})")

create, review = st.columns(2)
with create.container(border=True):
    st.subheader("Create")
    st.page_link(dance, label="Dance Studio", icon=":material/music_note:")
    st.page_link(dance, label="Test a six-step", query_params={"view":"test"}, icon=":material/footprint:")
    st.page_link("pages/0_Direct_Create.py", label="Direct Create", icon=":material/videocam:")
    st.page_link("pages/0_Write_a_Movie.py", label="Film, ad or trailer", icon=":material/movie:")
    st.page_link("pages/0_TV_Series.py", label="TV series", icon=":material/live_tv:")
    st.page_link("pages/0_Cast_Library.py", label="Cast Library", icon=":material/groups:")
with review.container(border=True):
    st.subheader("Review and edit")
    st.page_link(dance, label="Saved takes", query_params={"view":"saved"}, icon=":material/video_library:")
    st.page_link(dance, label="Inspect and repair", query_params={"view":"inspect"}, icon=":material/troubleshoot:")
    st.page_link(dance, label="Captions", query_params={"view":"captions"}, icon=":material/closed_caption:")
    st.page_link("pages/2_Professional_Script_Sync.py", label="Script sync", icon=":material/graphic_eq:")
    st.page_link("pages/4_Cinematic_Continuity.py", label="Continuity", icon=":material/compare:")
    st.page_link("pages/5_Director_Review.py", label="Director review", icon=":material/rate_review:")

st.subheader("Recent productions")
st.caption("Projects saved on this server. Use Saved takes for archived video clips.")
projects = list(studio_desk.project_rows(runtime.list_runs(limit=60)))
if projects:
    stages = sorted({p["status"] for p in projects})
    stage = st.selectbox("Show projects", ["All",*stages],format_func=str.title)
    for project in [p for p in projects if stage == "All" or p["status"] == stage][:10]:
        with st.container(border=True):
            st.text(project["title"])
            st.caption(f'{project["status"].title()} · {project["updated"]}')
            st.code(project["id"], language=None)
else:
    st.info("No local production records yet.")
st.page_link("pages/9_Autonomous_Studio.py", label="Open saved productions", icon=":material/folder_open:")
with st.expander("Equipment and models"):
    st.caption("These checks run on the studio server. A configured service can still be offline. "
               "No paid job is submitted.")
    if st.button("Check this studio"):
        st.session_state["desk_checks"] = studio_desk.readiness()
    for label, ok, state in st.session_state.get("desk_checks", []):
        st.write(f'**{label}** · {state if ok else "Unavailable"}')
