from typing import Literal

from pydantic import BaseModel, Field


class CandidateProfile(BaseModel):
    name: str = "Sudarshan T."
    location: str = "Bengaluru, India"
    designation: str = "Software Engineer"
    company: str = "Intelizign Lifecycle Services"
    employment_period: str = "November 2022 – Present"
    experience_years: float = 4
    education: str = "B.E. Mechanical Engineering, K.S. Institute of Technology, 2020"
    current_ctc_lpa: float = 6
    minimum_ctc_lpa: float = 7
    notice_period_days: int = 30
    employment_status: str = "Currently employed"
    location_preference: str = "Bengaluru preferred; open to remote"
    work_preference: str = "India and international remote roles that permit working from India"
    skills: list[str] = Field(default_factory=lambda: [
        "Python", "C", "C++", "Java", "Pandas", "NumPy", "Matplotlib", "Seaborn",
        "Scikit-learn", "Flask", "FastAPI", "SQL", "PostgreSQL", "Azure SQL",
        "Linear Regression", "Logistic Regression", "Decision Trees", "Random Forest",
        "XGBoost", "KMeans", "Azure ML", "Azure Data Factory", "Azure Blob Storage",
        "Power BI", "Excel", "Teamcenter", "ITK", "BMIDE", "Git",
    ])
    excluded_skills: list[str] = Field(default_factory=lambda: ["Docker", "MLflow", "LangChain", "LangGraph"])
    experience: list[str] = Field(default_factory=lambda: [
        "Developed C++ Teamcenter automation utilities, reducing execution time from 8 minutes to 45 seconds.",
        "Worked on Teamcenter ITK customization and BMIDE.",
        "Audited XML import files and developed Excel-based error reports.",
        "Executed batch operations and collected runtime performance data.",
    ])
    projects: list[str] = Field(default_factory=lambda: [
        "Conversational Memory Assistant: JSON memory storage, keyword retrieval, research into MemGPT and Mem0, and experiments with LLM-based memory extraction.",
        "AI Coworker: Streamlit task-management prototype with mock agents; LLM integration is pending.",
        "Customer Segmentation: RFM analysis and KMeans on approximately 4,300 customers.",
        "Hotel Data Analysis: Excel dashboard using approximately 130,000 booking records.",
        "Flight Price Prediction: XGBoost project, no longer maintained; previously achieved R² 0.843.",
    ])
    portfolio: str = "https://sudarshan-t-1999.github.io/"
    linkedin: str = "https://www.linkedin.com/in/sudarshan-t/"
    github: str = "https://github.com/Sudarshan-t-1999"


class JobListing(BaseModel):
    id: str
    source: str
    title: str
    company: str
    location: str = "Remote"
    description: str = ""
    url: str
    salary_min: float | None = None
    salary_max: float | None = None
    salary_currency: str | None = None
    salary_period: str | None = None
    employment_type: str | None = None
    posted_at: str | None = None
    tags: list[str] = Field(default_factory=list)
    role_category: Literal["Direct match", "Adjacent match", "Unrelated"] = "Unrelated"
    discovery_keywords: list[str] = Field(default_factory=list)
    remote_eligibility: Literal["Remote", "Hybrid", "On-site", "Unknown"] = "Unknown"
    geographic_eligibility: Literal["Eligible", "Ineligible", "Unclear"] = "Unclear"
    salary_eligibility: Literal["Eligible", "Ineligible", "Unclear"] = "Unclear"
    evaluation_attempts: int = 0


class MissingSkillAssessment(BaseModel):
    skill: str = Field(min_length=1)
    requirement: Literal["Essential", "Preferred", "Unclear"] = "Unclear"
    job_evidence: str = "Not stated"


class SkillMatch(BaseModel):
    skill: str = Field(min_length=1)
    job_requirement: str = Field(min_length=1)
    profile_evidence: str = Field(min_length=1)


class ProjectMatch(BaseModel):
    project: str = Field(min_length=1)
    job_requirement: str = Field(min_length=1)
    profile_evidence: str = Field(min_length=1)


class Evaluation(BaseModel):
    score: int = Field(ge=0, le=100)
    recommendation: Literal["Apply", "Review", "Skip"]
    explanation: str = Field(min_length=1)
    technical_relevance: int | None = Field(default=None, ge=0, le=100)
    role_alignment: str = "Not assessed"
    matching_skills: list[str] = Field(default_factory=list)
    skill_matches: list[SkillMatch] = Field(default_factory=list)
    transferable_skills: list[str] = Field(default_factory=list)
    missing_skills: list[str] = Field(default_factory=list)
    missing_skill_assessments: list[MissingSkillAssessment] = Field(default_factory=list)
    relevant_experience: list[str] = Field(default_factory=list)
    project_relevance: str = "Not assessed"
    project_matches: list[ProjectMatch] = Field(default_factory=list)
    experience_compatibility: str = "Not assessed"
    experience_gap: str = "Not stated"
    potential_concerns: list[str] = Field(default_factory=list)
    geographic_eligibility: Literal["Eligible", "Ineligible", "Unclear"] = "Unclear"
    geographic_notes: str = "Not assessed"
    salary_notes: str = "Not assessed"
    salary_eligibility: Literal["Eligible", "Ineligible", "Unclear"] = "Unclear"
    salary_conversion_rate: float | None = None
    salary_conversion_date: str | None = None
    salary_conversion_source: str | None = None
    salary_annual_inr_min: float | None = None
    salary_annual_inr_max: float | None = None
    evaluated_at: str | None = None
    # Retained for old saved evaluations; new results use geographic_eligibility.
    location_eligible: bool = True
    salary_eligible: bool
