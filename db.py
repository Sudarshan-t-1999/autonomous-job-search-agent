import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from models import CandidateProfile, Evaluation, JobListing
from role_classifier import classify_geography, classify_remote_eligibility, classify_role, classify_salary

DB_PATH = Path(__file__).with_name("jobs.sqlite3")


def connect(path: Path = DB_PATH) -> sqlite3.Connection:
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.execute("""CREATE TABLE IF NOT EXISTS jobs (
        id TEXT PRIMARY KEY, source TEXT NOT NULL, title TEXT NOT NULL, company TEXT NOT NULL,
        location TEXT NOT NULL, description TEXT NOT NULL, url TEXT NOT NULL, salary_min INTEGER,
        salary_max INTEGER, salary_currency TEXT, employment_type TEXT, posted_at TEXT,
        tags TEXT NOT NULL, evaluation TEXT, status TEXT NOT NULL DEFAULT 'New', discovered_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        salary_period TEXT, role_category TEXT, discovery_keywords TEXT NOT NULL DEFAULT '[]',
        remote_eligibility TEXT NOT NULL DEFAULT 'Unknown', geographic_eligibility TEXT NOT NULL DEFAULT 'Unclear',
        salary_eligibility TEXT NOT NULL DEFAULT 'Unclear', evaluation_attempts INTEGER NOT NULL DEFAULT 0
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS profile (
        id INTEGER PRIMARY KEY CHECK (id=1), data TEXT NOT NULL
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS relevance_feedback (
        job_id TEXT NOT NULL, flag TEXT NOT NULL CHECK(flag IN ('False positive','False negative')),
        notes TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY(job_id, flag), FOREIGN KEY(job_id) REFERENCES jobs(id) ON DELETE CASCADE
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS evaluation_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT NOT NULL, evaluated_at TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('succeeded','failed')),
        evaluation TEXT, error TEXT, raw_response TEXT
    )""")
    history_columns = {row[1] for row in db.execute("PRAGMA table_info(evaluation_history)")}
    if "raw_response" not in history_columns:
        db.execute("ALTER TABLE evaluation_history ADD COLUMN raw_response TEXT")
    columns = {row[1] for row in db.execute("PRAGMA table_info(jobs)")}
    migrations = {
        "salary_period": "TEXT",
        "role_category": "TEXT",
        "discovery_keywords": "TEXT NOT NULL DEFAULT '[]'",
        "remote_eligibility": "TEXT NOT NULL DEFAULT 'Unknown'",
        "geographic_eligibility": "TEXT NOT NULL DEFAULT 'Unclear'",
        "salary_eligibility": "TEXT NOT NULL DEFAULT 'Unclear'",
        "evaluation_attempts": "INTEGER NOT NULL DEFAULT 0",
        "evaluation_timestamp": "TEXT",
        "evaluation_error": "TEXT",
    }
    for name, definition in migrations.items():
        if name not in columns:
            db.execute(f"ALTER TABLE jobs ADD COLUMN {name} {definition}")
    # Backfill only old rows that have never been classified. Normal reads and
    # the audit view must not alter an existing saved classification.
    legacy_rows = db.execute("SELECT id,source,title,location,description,salary_min,salary_max,salary_currency,salary_period,evaluation FROM jobs WHERE role_category IS NULL").fetchall()
    for row in legacy_rows:
        role = classify_role(row["title"], row["description"])
        geography = classify_geography(row["location"], row["description"])
        remote = classify_remote_eligibility(row["location"], row["description"], source_remote=row["source"] == "Remote OK")
        salary = classify_salary(row["salary_min"], row["salary_max"], row["salary_currency"], row["salary_period"])
        db.execute("""UPDATE jobs SET role_category=?,
                     discovery_keywords=CASE WHEN discovery_keywords='[]' THEN '[\"legacy listing\"]' ELSE discovery_keywords END,
                     remote_eligibility=?, geographic_eligibility=?, salary_eligibility=?,
                     evaluation_attempts=CASE WHEN role_category IS NULL AND evaluation IS NOT NULL THEN 1 ELSE evaluation_attempts END WHERE id=?""",
                   (role, remote, geography, salary, row["id"]))
    db.commit()
    return db


def load_profile(path: Path = DB_PATH) -> CandidateProfile:
    with connect(path) as db:
        row = db.execute("SELECT data FROM profile WHERE id=1").fetchone()
    return CandidateProfile.model_validate_json(row[0]) if row else CandidateProfile()


def save_profile(profile: CandidateProfile, path: Path = DB_PATH) -> None:
    with connect(path) as db:
        db.execute("INSERT INTO profile(id,data) VALUES(1,?) ON CONFLICT(id) DO UPDATE SET data=excluded.data",
                   (profile.model_dump_json(),))


def save_jobs(jobs: list[JobListing], path: Path = DB_PATH) -> int:
    with connect(path) as db:
        inserted = 0
        for job in jobs:
            data = job.model_dump() | {
                "tags": json.dumps(job.tags),
                "discovery_keywords": json.dumps(job.discovery_keywords),
            }
            before = db.total_changes
            db.execute("""INSERT OR IGNORE INTO jobs
                (id,source,title,company,location,description,url,salary_min,salary_max,salary_currency,salary_period,
                 employment_type,posted_at,tags,role_category,discovery_keywords,remote_eligibility,geographic_eligibility,
                 salary_eligibility,evaluation_attempts)
                VALUES (:id,:source,:title,:company,:location,:description,:url,:salary_min,:salary_max,:salary_currency,
                 :salary_period,:employment_type,:posted_at,:tags,:role_category,:discovery_keywords,:remote_eligibility,
                 :geographic_eligibility,:salary_eligibility,:evaluation_attempts)""", data)
            inserted += db.total_changes - before
            if db.total_changes == before:
                row = db.execute("SELECT discovery_keywords FROM jobs WHERE id=?", (job.id,)).fetchone()
                keywords = list(dict.fromkeys(json.loads(row[0]) + job.discovery_keywords)) if row else job.discovery_keywords
                db.execute("UPDATE jobs SET discovery_keywords=? WHERE id=?", (json.dumps(keywords), job.id))
        return inserted


def list_jobs(path: Path = DB_PATH) -> list[dict]:
    with connect(path) as db:
        rows = db.execute("SELECT * FROM jobs ORDER BY discovered_at DESC, title").fetchall()
    result = []
    for row in rows:
        item = dict(row)
        item["tags"] = json.loads(item["tags"])
        item["discovery_keywords"] = json.loads(item["discovery_keywords"])
        item["evaluation"] = Evaluation.model_validate_json(item["evaluation"]) if item["evaluation"] else None
        result.append(item)
    return result


def save_evaluation(job_id: str, evaluation: Evaluation, path: Path = DB_PATH) -> None:
    evaluated_at = evaluation.evaluated_at or datetime.now(timezone.utc).isoformat()
    saved = evaluation.model_copy(update={"evaluated_at": evaluated_at})
    with connect(path) as db:
        db.execute("UPDATE jobs SET evaluation=?,evaluation_timestamp=?,evaluation_error=NULL WHERE id=?",
                   (saved.model_dump_json(), evaluated_at, job_id))
        db.execute("INSERT INTO evaluation_history(job_id,evaluated_at,status,evaluation) VALUES(?,?,'succeeded',?)",
                   (job_id, evaluated_at, saved.model_dump_json()))


def save_evaluation_failure(job_id: str, error: str, path: Path = DB_PATH, *, count_attempt: bool = True, raw_response: str | None = None) -> None:
    evaluated_at = datetime.now(timezone.utc).isoformat()
    with connect(path) as db:
        db.execute("""UPDATE jobs SET evaluation_attempts=evaluation_attempts+?,
                     evaluation_timestamp=?,evaluation_error=? WHERE id=?""",
                   (int(count_attempt), evaluated_at, error, job_id))
        db.execute("INSERT INTO evaluation_history(job_id,evaluated_at,status,error,raw_response) VALUES(?,?,'failed',?,?)",
                   (job_id, evaluated_at, error, raw_response))


def list_evaluation_history(job_id: str | None = None, path: Path = DB_PATH) -> list[dict]:
    with connect(path) as db:
        if job_id is None:
            rows = db.execute("""SELECT job_id,evaluated_at,status,evaluation,error,raw_response FROM evaluation_history
                                ORDER BY id DESC""").fetchall()
        else:
            rows = db.execute("""SELECT job_id,evaluated_at,status,evaluation,error,raw_response FROM evaluation_history
                                WHERE job_id=? ORDER BY id DESC""", (job_id,)).fetchall()
    history = []
    for row in rows:
        entry = dict(row)
        entry["evaluation"] = Evaluation.model_validate_json(entry["evaluation"]) if entry["evaluation"] else None
        history.append(entry)
    return history


def mark_evaluation_attempt(job_id: str, path: Path = DB_PATH) -> None:
    with connect(path) as db:
        db.execute("UPDATE jobs SET evaluation_attempts=evaluation_attempts+1 WHERE id=?", (job_id,))


def get_job_counts(path: Path = DB_PATH) -> dict:
    with connect(path) as db:
        totals = db.execute("""SELECT COUNT(*) AS total,
            COALESCE(SUM(role_category='Direct match'),0) AS direct,
            COALESCE(SUM(role_category='Adjacent match'),0) AS adjacent,
            COALESCE(SUM(role_category='Unrelated'),0) AS unrelated,
            COALESCE(SUM(geographic_eligibility='Ineligible'),0) AS geography_ineligible,
            COALESCE(SUM(evaluation_attempts > 0),0) AS sent_to_llm FROM jobs""").fetchone()
        sources = db.execute("SELECT source,COUNT(*) AS total FROM jobs GROUP BY source ORDER BY source").fetchall()
    return {**dict(totals), "sources": [dict(row) for row in sources]}


def save_relevance_feedback(job_id: str, flag: str, notes: str = "", path: Path = DB_PATH) -> None:
    if flag not in {"False positive", "False negative"}:
        raise ValueError("Unsupported relevance feedback flag")
    with connect(path) as db:
        db.execute("""INSERT INTO relevance_feedback(job_id,flag,notes) VALUES(?,?,?)
                      ON CONFLICT(job_id,flag) DO UPDATE SET notes=excluded.notes,
                      updated_at=CURRENT_TIMESTAMP""", (job_id, flag, notes.strip()))


def list_relevance_feedback(path: Path = DB_PATH) -> list[dict]:
    with connect(path) as db:
        rows = db.execute("""SELECT f.job_id,f.flag,f.notes,f.updated_at,j.title,j.company,j.source
                            FROM relevance_feedback f JOIN jobs j ON j.id=f.job_id
                            ORDER BY f.updated_at DESC""").fetchall()
    return [dict(row) for row in rows]


def set_status(job_id: str, status: str, path: Path = DB_PATH) -> None:
    if status not in {"New", "Interested", "Applied", "Rejected", "Closed"}:
        raise ValueError("Unsupported status")
    with connect(path) as db:
        db.execute("UPDATE jobs SET status=? WHERE id=?", (status, job_id))
