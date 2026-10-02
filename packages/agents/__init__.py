"""Typed, narrowly scoped workflow agents."""

from .answer_mapping import AnswerMappingAgent
from .page_analysis import ApplicationPageAnalysisAgent
from .profile_intake import (
    CandidateProfileIntakeAgent,
    ResumeAttributeCatalogAgent,
    ResumeExtractionAgent,
    ResumeProfileValidationAgent,
)
from .profile_persistence import CandidateProfilePersistenceAgent
from .registry import AgentRegistry
from .resume_validation import ResumeProfileCriticAgent, ResumeProfileRepairAgent
from .validation import FillPlanAgent, PlanCriticAgent, ValidationRecoveryAgent
from .workflow import ApplicationResolutionWorkflow

__all__ = [
    "AnswerMappingAgent",
    "AgentRegistry",
    "ApplicationPageAnalysisAgent",
    "ApplicationResolutionWorkflow",
    "CandidateProfileIntakeAgent",
    "CandidateProfilePersistenceAgent",
    "FillPlanAgent",
    "PlanCriticAgent",
    "ResumeAttributeCatalogAgent",
    "ResumeExtractionAgent",
    "ResumeProfileValidationAgent",
    "ResumeProfileCriticAgent",
    "ResumeProfileRepairAgent",
    "ValidationRecoveryAgent",
]
