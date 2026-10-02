from __future__ import annotations

import re
from collections import Counter

from packages.domain.schemas import FieldManifest, ResolvePageRequest

from .contracts import FieldReview, PageAnalysisResult

LANGUAGE_MARKERS = {
    "es": ("nombre", "apellido", "correo", "tel\u00e9fono", "experiencia", "educaci\u00f3n"),
    "fr": (
        "pr\u00e9nom",
        "nom",
        "courriel",
        "t\u00e9l\u00e9phone",
        "exp\u00e9rience",
        "\u00e9ducation",
    ),
    "de": ("vorname", "nachname", "e-mail", "telefon", "erfahrung", "ausbildung"),
    "pt": ("nome", "sobrenome", "e-mail", "telefone", "experi\u00eancia", "educa\u00e7\u00e3o"),
}

ENGLISH_MARKERS = ("experience", "education", "skills", "responsibilities", "professional", "developer", "engineer")


def detect_language(text: str) -> str:
    normalized = re.sub(r"\s+", " ", text.lower())
    def count_markers(markers):
        return sum(len(re.findall(rf"(?<![\w]){re.escape(marker)}(?![\w])", normalized)) for marker in markers)

    scores = {language: count_markers(markers) for language, markers in LANGUAGE_MARKERS.items()}
    english_score = count_markers(ENGLISH_MARKERS)
    language, score = max(scores.items(), key=lambda item: item[1], default=("en", 0))
    # Count short markers as words so French ``nom`` is not found inside
    # ``Amazon`` or another English technology name.
    return language if score and score > english_score else "en"


class ApplicationPageAnalysisAgent:
    """Normalize the extension's safe DOM manifest before answer resolution."""

    name = "application_page_analysis"
    version = "1.0.0"

    def run(self, request: ResolvePageRequest) -> PageAnalysisResult:
        fields: list[FieldManifest] = []
        for field in request.fields:
            cleaned_name = re.sub(r"\s+", " ", field.accessible_name).strip()
            cleaned_instructions = (
                re.sub(r"\s+", " ", field.instructions).strip() if field.instructions else None
            )
            fields.append(
                field.model_copy(
                    update={"accessible_name": cleaned_name, "instructions": cleaned_instructions}
                )
            )
        source_text = " ".join(
            [request.page.title, request.page.job_title or "", request.page.employer or ""]
            + [
                " ".join(filter(None, [field.accessible_name, field.instructions]))
                for field in fields
            ]
        )
        language = detect_language(source_text)
        fields = [field.model_copy(update={"source_language": language}) for field in fields]
        counts = Counter(field.control for field in fields)
        unsupported = sum(1 for field in fields if not field.frame_supported)
        reviewed_fields = [
            FieldReview(
                field_id=field.field_id,
                question=field.accessible_name,
                control=field.control,
                required=field.required,
                option_count=len(field.options),
                current_value_present=field.current_value_summary not in (None, "", "Choose", "Select one"),
                supported=field.frame_supported,
                review_reason=(
                    "Manual review: the field is outside the supported frame boundary."
                    if not field.frame_supported
                    else "Ready for deterministic mapping and approved-evidence retrieval."
                ),
            )
            for field in fields
        ]
        return PageAnalysisResult(
            agent=self.name,
            version=self.version,
            page=request.page,
            fields=fields,
            source_language=language,
            required_fields=sum(1 for field in fields if field.required),
            unsupported_fields=unsupported,
            control_counts=dict(counts),
            reviewed_fields=reviewed_fields,
        )
