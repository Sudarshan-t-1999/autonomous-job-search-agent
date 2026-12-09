import logging
import streamlit as st
from pydantic import ValidationError

import db
from discovery import discover_all, should_evaluate
from evaluator import (
    LLMConfigurationError,
    MissingAPIKeyError,
    api_key_available,
    evaluate,
    redact_api_key,
)
from models import CandidateProfile, JobListing
from relevance_audit import MIN_DESCRIPTION_CHARS, TARGET_ROLES, audit_summary, classification_reason, target_role
from duplicate_audit import find_possible_duplicates

logger = logging.getLogger(__name__)

st.set_page_config(page_title="Job search agent", page_icon=":material/work:", layout="wide")
st.title("Job search agent")
st.caption("Discover remote engineering roles, assess factual fit, and track applications.")

profile = db.load_profile()
with st.sidebar:
    st.header("Candidate profile")
    st.caption("LLM API key: Available" if api_key_available() else "LLM API key: Not configured")
    with st.form("profile_form"):
        name = st.text_input("Name", profile.name)
        location = st.text_input("Location", profile.location)
        designation = st.text_input("Current designation", profile.designation)
        company = st.text_input("Current company", profile.company)
        experience = st.number_input("Years of experience", min_value=0.0, max_value=60.0, value=float(profile.experience_years), step=0.5)
        minimum_ctc = st.number_input("Minimum expected CTC (LPA)", min_value=0.0, value=float(profile.minimum_ctc_lpa), step=1.0)
        notice = st.number_input("Notice period (days)", min_value=0, value=profile.notice_period_days)
        skills_text = st.text_area("Skills (comma separated)", ", ".join(profile.skills), height=110)
        experience_text = st.text_area("Professional experience (one fact per line)", "\n".join(profile.experience), height=120)
        projects_text = st.text_area("Projects (one fact per line)", "\n".join(profile.projects), height=130)
        if st.form_submit_button("Save profile", type="primary", width="stretch"):
            try:
                updated = profile.model_copy(update={"name": name, "location": location, "designation": designation,
                    "company": company, "experience_years": experience, "minimum_ctc_lpa": minimum_ctc,
                    "notice_period_days": int(notice), "skills": [x.strip() for x in skills_text.split(",") if x.strip()],
                    "experience": [x.strip() for x in experience_text.splitlines() if x.strip()],
                    "projects": [x.strip() for x in projects_text.splitlines() if x.strip()]})
                CandidateProfile.model_validate(updated.model_dump())
                db.save_profile(updated)
                st.success("Profile saved.")
                st.rerun()
            except ValidationError as exc:
                st.error(str(exc))

if st.button("Discover targeted roles", type="primary", icon=":material/travel_explore:"):
    try:
        with st.spinner("Searching targeted job sourcesâ€¦"):
            st.session_state.last_discovery = discover_all()
        st.rerun()
    except Exception as exc:
        st.error(f"Discovery failed: {exc}")

if st.session_state.get("last_discovery"):
    report = st.session_state.last_discovery
    st.subheader("Latest discovery run")
    st.write(
        f"Fetched {report['total_fetched']} unique listings; saved {report['inserted']} new listings. "
        f"{report['direct']} direct, {report['adjacent']} adjacent, {report['unrelated']} unrelated; "
        f"{report['geography_ineligible']} explicitly geographically ineligible."
    )
    st.dataframe(
        [{key: source.get(key, "") for key in ("source", "fetched", "inserted", "direct", "adjacent", "unrelated", "geography_ineligible", "error")}
         for source in report["sources"]],
        hide_index=True,
        alt="Fetched listing counts by source for the latest discovery run",
    )
    for category in ("Direct match", "Adjacent match", "Unrelated"):
        with st.expander(f"{category} examples"):
            examples = report.get(category, [])
            if examples:
                for example in examples:
                    st.markdown(f"[{example['title']} â€” {example['company']}]({example['url']}) Â· {example['source']}")
            else:
                st.caption("No examples in the latest run.")

jobs = db.list_jobs()
queue = [job for job in jobs if should_evaluate(job)]
unevaluated = [job for job in queue if not job["evaluation"]]
if "evaluation_errors" not in st.session_state:
    st.session_state.evaluation_errors = []
if "evaluation_success" not in st.session_state:
    st.session_state.evaluation_success = ""

if st.session_state.evaluation_errors:
    st.error("Some evaluations failed. Successful results were preserved; failed jobs remain available to retry.")
    for message in st.session_state.evaluation_errors:
        st.error(message)
for job in queue:
    if job.get("evaluation_error"):
        st.error(f"Saved evaluation failure â€” {job['title']}: {job['evaluation_error']}")
if st.session_state.evaluation_success:
    st.success(st.session_state.evaluation_success)

if unevaluated:
    action = "Retry" if st.session_state.evaluation_errors or any(job.get("evaluation_error") for job in unevaluated) else "Evaluate"
    if st.button(f"{action} {len(unevaluated)} relevant jobs", icon=":material/auto_awesome:"):
        errors = []
        completed = 0
        st.session_state.evaluation_errors = []
        st.session_state.evaluation_success = ""
        progress = st.progress(0, text="Evaluating jobsâ€¦")
        with st.spinner("Waiting for LLM evaluation resultsâ€¦"):
            for index, job in enumerate(unevaluated):
                try:
                    listing = JobListing.model_validate(job)
                    result = evaluate(listing, db.load_profile())
                    db.mark_evaluation_attempt(job["id"])
                    db.save_evaluation(job["id"], result)
                    completed += 1
                except Exception as exc:
                    safe_error = redact_api_key(f"{type(exc).__name__}: {exc}") or type(exc).__name__
                    safe_exc = RuntimeError(safe_error)
                    logger.error("Evaluation failed for job %s (%s): %s", job["id"], job["title"], safe_error,
                                 exc_info=(RuntimeError, safe_exc, exc.__traceback__))
                    db.save_evaluation_failure(
                        job["id"], safe_error,
                        count_attempt=not isinstance(exc, (MissingAPIKeyError, LLMConfigurationError)),
                        raw_response=redact_api_key(getattr(exc, "raw_response", None)),
                    )
                    errors.append(f"{job['title']}: {safe_error}")
                    if isinstance(exc, (MissingAPIKeyError, LLMConfigurationError)):
                        break
                progress.progress((index + 1) / len(unevaluated), text=f"Processed {index + 1}/{len(unevaluated)}")
        st.session_state.evaluation_errors = errors
        if completed:
            st.session_state.evaluation_success = f"Saved {completed} evaluation result(s)."
        st.rerun()

jobs = db.list_jobs()
counts = db.get_job_counts()
with st.container(horizontal=True):
    st.metric("Direct matches", counts["direct"], border=True)
    st.metric("Adjacent matches", counts["adjacent"], border=True)
    st.metric("Unrelated filtered out", counts["unrelated"], border=True)
    st.metric("Geographically ineligible", counts["geography_ineligible"], border=True)
    st.metric("Sent for LLM evaluation", counts["sent_to_llm"], border=True)
with st.expander("Listings by source"):
    st.dataframe(counts["sources"], hide_index=True, alt="Saved listing counts by job source")

st.header("Suitability Evaluation")
st.caption("Only direct and adjacent roles are evaluated. Failed or unevaluated listings can be retried; saved successful evaluations are skipped.")
st.write(f"{len(queue)} relevant listing(s); {len(unevaluated)} waiting for evaluation.")
evaluation_col1, evaluation_col2, evaluation_col3 = st.columns(3)
with evaluation_col1:
    role_filter = st.selectbox("Target role", ["All roles", *TARGET_ROLES], key="evaluation_role_filter")
with evaluation_col2:
    score_filter = st.slider("Suitability score", 0, 100, (0, 100), key="evaluation_score_filter")
with evaluation_col3:
    recommendation_filter = st.multiselect("Recommendation", ["Apply", "Review", "Skip"],
                                           default=["Apply", "Review", "Skip"], key="evaluation_recommendation_filter")

evaluated_jobs = [job for job in queue if job["evaluation"]]
recommendation_order = {"Apply": 0, "Review": 1, "Skip": 2}
evaluated_jobs.sort(key=lambda job: (recommendation_order.get(job["evaluation"].recommendation, 3),
                                     -job["evaluation"].score, job["title"].lower()))
visible_evaluations = [job for job in evaluated_jobs
                       if (role_filter == "All roles" or target_role(job) == role_filter)
                       and score_filter[0] <= job["evaluation"].score <= score_filter[1]
                       and job["evaluation"].recommendation in recommendation_filter]
evaluation_history = db.list_evaluation_history()
history_by_job = {}
for entry in evaluation_history:
    history_by_job.setdefault(entry["job_id"], []).append(entry)

if not visible_evaluations:
    st.info("No saved evaluations match these filters. Evaluate relevant jobs above to populate this section.")
for job in visible_evaluations:
    result = job["evaluation"]
    with st.expander(f"{result.recommendation} Â· {result.score}/100 Â· {job['title']} â€” {job['company']}"):
        st.link_button("Open original posting", job["url"], icon=":material/open_in_new:")
        st.markdown(f"**Role classification:** {job['role_category']}  \n**Role alignment:** {result.role_alignment}")
        st.markdown(f"**Suitability score:** {result.score}/100  \n**Recommendation:** {result.recommendation}  \n**Explanation:** {result.explanation}")
        st.markdown(f"**Technical relevance:** {result.technical_relevance if result.technical_relevance is not None else 'Not assessed'}/100")
        st.markdown("**Matching skills:** " + (", ".join(result.matching_skills) or "None identified"))
        st.markdown("**Transferable skills:** " + (", ".join(result.transferable_skills) or "None identified"))
        st.markdown("**Relevant professional experience:** " + ("; ".join(result.relevant_experience) or "Not identified in profile"))
        st.markdown("**Project relevance:** " + result.project_relevance)
        st.markdown("**Missing skills:** " + (", ".join(result.missing_skills) or "None identified"))
        if result.missing_skill_assessments:
            st.dataframe([item.model_dump() for item in result.missing_skill_assessments], hide_index=True,
                         alt="Missing skills and whether each is essential or preferred")
        st.markdown(f"**Experience compatibility:** {result.experience_compatibility}  \n**Experience gap:** {result.experience_gap}")
        st.markdown(f"**Location/work eligibility:** {result.geographic_eligibility} â€” {result.geographic_notes}")
        st.markdown(f"**Salary compatibility:** {result.salary_eligibility} ? {result.salary_notes}")
        if result.salary_conversion_rate is not None:
            st.caption(f"Conversion: 1 {job.get('salary_currency') or 'INR'} = {result.salary_conversion_rate:g} INR; rate date {result.salary_conversion_date or "not applicable (INR identity)"}; source {result.salary_conversion_source}")
        if result.skill_matches:
            st.dataframe([item.model_dump() for item in result.skill_matches], hide_index=True, alt="Skills connected to specific job requirements and profile evidence")
        if result.project_matches:
            st.dataframe([item.model_dump() for item in result.project_matches], hide_index=True, alt="Projects connected to specific job requirements and profile evidence")
        st.markdown("**Potential concerns:** " + ("; ".join(result.potential_concerns) or "None identified"))
        st.caption(f"Evaluated at: {job.get('evaluation_timestamp') or result.evaluated_at or 'Timestamp unavailable'}")
        with st.expander("Evaluation history"):
            entries = history_by_job.get(job["id"], [])
            if entries:
                for entry in entries:
                    st.markdown(f"**{entry['evaluated_at']} â€” {entry['status']}**")
                    if entry["error"]:
                        st.error(entry["error"])
                        if entry.get("raw_response"):
                            with st.expander("Original failed response (API key redacted)"):
                                st.code(entry["raw_response"], language="json")
                    elif entry["evaluation"]:
                        st.write(f"{entry['evaluation'].recommendation} Â· {entry['evaluation'].score}/100 Â· {entry['evaluation'].explanation}")
            else:
                st.caption("No evaluation history was recorded for this legacy result.")

failed_jobs = [job for job in queue if not job["evaluation"] and job.get("evaluation_error")]
if failed_jobs:
    with st.expander(f"Failed evaluation history ({len(failed_jobs)})"):
        for job in failed_jobs:
            st.markdown(f"**{job['title']} â€” {job['company']}** Â· {job.get('evaluation_timestamp') or 'Time unavailable'}")
            st.error(job["evaluation_error"])
            for entry in history_by_job.get(job["id"], []):
                if entry["status"] == "failed":
                    st.caption(f"{entry['evaluated_at']}: {entry['error']}")
                    if entry.get("raw_response"):
                        with st.expander(f"Original response ? {entry['evaluated_at']}"):
                            st.code(entry["raw_response"], language="json")

st.header("Relevance Audit")
st.caption("Read-only review of saved classifications. Audit role buckets are reporting labels and do not change the saved classifier result.")
audit = audit_summary(jobs)
audit_direct, audit_adjacent = st.columns(2)
with audit_direct:
    st.metric("Direct listings", counts["direct"])
with audit_adjacent:
    st.metric("Adjacent listings", counts["adjacent"])
st.dataframe(
    [{"Target role": role, "Direct": values["direct"], "Adjacent": values["adjacent"]}
     for role, values in audit["by_role"].items()],
    hide_index=True,
    alt="Direct and adjacent listings by audit target role",
)
audit_quality = st.columns(3)
audit_quality[0].metric("Insufficient description", audit["insufficient_descriptions"])
audit_quality[1].metric("Exact duplicate URLs", audit["duplicate_url_listings"])
audit_quality[2].metric("Expired postings", audit["expired_status"])
st.caption(
    f"Descriptions shorter than {MIN_DESCRIPTION_CHARS} cleaned characters are counted as insufficient. "
    "Duplicate count means extra records sharing an exact normalized original URL; similar titles are not assumed duplicates. "
    "Expired status is not checked because the app does not probe job pages."
)

selected_role = st.selectbox("Filter audit listings by target role", ["All target roles", *TARGET_ROLES], key="audit_role_filter")
direct_audit_jobs = [job for job in jobs if job["role_category"] == "Direct match"
                     and (selected_role == "All target roles" or target_role(job) == selected_role)]
adjacent_audit_jobs = [job for job in jobs if job["role_category"] == "Adjacent match"
                       and (selected_role == "All target roles" or target_role(job) == selected_role)]

def audit_rows(listings):
    return [{"Job title": job["title"], "Company": job["company"], "Location": job["location"],
             "Source": job["source"], "Job URL": job["url"], "Classification reason": classification_reason(job),
             "Discovery keywords": ", ".join(job["discovery_keywords"])} for job in listings]

url_column = {"Job URL": st.column_config.LinkColumn("Job URL", display_text="Open posting")}
with st.expander(f"Direct matches ({len(direct_audit_jobs)})", expanded=True):
    st.dataframe(audit_rows(direct_audit_jobs), hide_index=True, column_config=url_column,
                 alt="Direct match listings with classification reasons and discovery terms")
with st.expander(f"Adjacent matches ({len(adjacent_audit_jobs)})", expanded=False):
    st.dataframe(audit_rows(adjacent_audit_jobs), hide_index=True, column_config=url_column,
                 alt="Adjacent match listings with classification reasons and discovery terms")

st.subheader("Potential near-duplicate postings")
duplicate_pairs = find_possible_duplicates(jobs)
st.caption("These are similarity flags for manual inspection only. Listings are never merged or removed; distinct roles, descriptions, or locations remain separate.")
if duplicate_pairs:
    for index, pair in enumerate(duplicate_pairs, start=1):
        first, second = pair["first"], pair["second"]
        with st.expander(f"Possible duplicate {index}: {first['title']} â€” {first['company']} ({pair['confidence']:.0%} similarity)"):
            left, right = st.columns(2)
            with left:
                st.markdown(f"**{first['title']}** Â· {first['company']}\n\n{first['location']} Â· {first['source']}")
                st.link_button("Open first posting", first["url"], key=f"dup_first_{index}")
            with right:
                st.markdown(f"**{second['title']}** Â· {second['company']}\n\n{second['location']} Â· {second['source']}")
                st.link_button("Open second posting", second["url"], key=f"dup_second_{index}")
            st.caption(f"Title {pair['title_similarity']:.0%} Â· Location {pair['location_similarity']:.0%} Â· Description {pair['description_similarity']:.0%}")
else:
    st.info("No likely near-duplicate pairs found.")

st.subheader("Flag a classification for review")
st.caption("Flag a direct/adjacent listing as a false positive, or an unrelated listing as a false negative. Flags are stored separately and never modify the listing or its classification.")
flag_candidates = {job["id"]: job for job in jobs}
if flag_candidates:
    with st.form("relevance_feedback_form"):
        selected_id = st.selectbox(
            "Listing", list(flag_candidates),
            format_func=lambda job_id: f"{flag_candidates[job_id]['title']} â€” {flag_candidates[job_id]['company']} [{flag_candidates[job_id]['role_category']}]",
        )
        flag_type = st.radio("Review finding", ["False positive", "False negative"], horizontal=True)
        feedback_notes = st.text_input("Optional notes")
        submitted = st.form_submit_button("Save audit flag")
    if submitted:
        db.save_relevance_feedback(selected_id, flag_type, feedback_notes)
        st.success("Audit flag saved separately from the listing.")
feedback = db.list_relevance_feedback()
if feedback:
    st.dataframe(feedback, hide_index=True, alt="Saved false positive and false negative review flags")

show_unrelated = st.checkbox("Show unrelated jobs filtered from evaluation", value=False, key="show_unrelated")
visible_jobs = jobs if show_unrelated else [job for job in jobs if job["role_category"] != "Unrelated"]
statuses = ["All", "New", "Interested", "Applied", "Rejected", "Closed"]
status_filter = st.segmented_control("Application status", statuses, default="All", key="status_filter")
shown = visible_jobs if status_filter == "All" else [job for job in visible_jobs if job["status"] == status_filter]

if not shown:
    st.info("No matching listings are saved yet. Discover targeted roles to search the supported sources.")
for job in shown:
    evaluation = job["evaluation"]
    label = f"{job['title']} Â· {job['company']}" + (f" Â· {evaluation.score}/100" if evaluation else "")
    with st.expander(label):
        st.markdown(f"**Role category:** {job['role_category']}  \n**Location:** {job['location']}  \n**Work mode:** {job['remote_eligibility']}  \n**Geographic eligibility:** {job['geographic_eligibility']}  \n**Salary:** {job['salary_min'] if job['salary_min'] is not None else 'Undisclosed'}â€“{job['salary_max'] if job['salary_max'] is not None else 'Undisclosed'} {job['salary_currency'] or ''} {job['salary_period'] or ''}  \n**Salary eligibility:** {job['salary_eligibility']}  \n**Source:** {job['source']}  \n**Found by:** {', '.join(job['discovery_keywords']) or 'Unknown'}  \n**Posted:** {job['posted_at'] or 'Not provided'}")
        st.link_button("Open original listing", job["url"], icon=":material/open_in_new:")
        if evaluation:
            st.markdown(f"**Recommendation:** {evaluation.recommendation} Â· Overall match {evaluation.score}/100")
            st.write(evaluation.explanation)
            relevance = f"{evaluation.technical_relevance}/100" if evaluation.technical_relevance is not None else "Not available"
            st.caption(f"Technical/role relevance: {relevance}")
            st.caption("Transferable skills: " + (", ".join(evaluation.transferable_skills) or "None identified"))
            st.caption("Missing skills: " + (", ".join(evaluation.missing_skills) or "None identified"))
            st.caption("Experience gap: " + evaluation.experience_gap)
            st.caption(f"Geographic eligibility: {evaluation.geographic_eligibility} Â· {evaluation.geographic_notes}")
            st.caption(f"Salary eligible: {evaluation.salary_eligible}")
        else:
            st.info("No evaluation result has been saved yet. Use the evaluation button above; any failure will remain visible here.")
        st.markdown(job["description"][:12000] or "No description provided.", unsafe_allow_html=False)
        new_status = st.selectbox("Application status", ["New", "Interested", "Applied", "Rejected", "Closed"],
                                  index=["New", "Interested", "Applied", "Rejected", "Closed"].index(job["status"]),
                                  key=f"status_{job['id']}")
        if new_status != job["status"]:
            db.set_status(job["id"], new_status)
            st.rerun()

st.caption("Source: Remote OK public job feed. Listings are linked to their original posts. Applications are not submitted by this MVP.")
