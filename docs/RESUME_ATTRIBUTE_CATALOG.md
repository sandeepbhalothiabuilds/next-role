# Resume attribute catalog

NextRole uses a vendor-neutral catalog instead of maintaining a brittle list of
company-specific selectors. The current catalog is generated in
`packages/domain/resume_attributes.py` and contains 197 fields (125 repeatable)
across identity,
contact, links, profile, work experience, education, certifications, skills,
projects, awards, publications, languages, memberships, preferences, and
candidate-only compliance fields. Repeatable sections are represented as
`experience[].*`, `education[].*`, `certification[].*`, `skill[].*`, and
`project[].*`.

The catalog is deliberately broader than what a resume can prove. Each model
attribute has a source policy:

- `resume_explicit`: may become a proposed fact only when supported by resume evidence.
- `candidate_only`: remains unresolved until the candidate explicitly supplies and verifies it. This includes work authorization, sponsorship, salary, relocation, notice period, security clearance, and protected demographic data.

For each detected repeatable record, the extraction contract includes the
complete field set. Missing fields are returned as `absent` instead of being
silently dropped. Every found field includes the record index, confidence, and
evidence/source section when available. The candidate approves proposed facts
before they can be used for autofill.

## Industry field synthesis

The catalog is aligned to public schemas and application-form capabilities:

- [JSON Resume schema](https://jsonresume.org/schema) provides the portable
  baseline for basics, work, education, awards, certificates, publications,
  and profiles.
- [Greenhouse Job Board API](https://docs.greenhouse.io/job-board.html)
  documents employment company/title/start/current/end and education
  school/degree/discipline/start/end fields.
- [Ashby application forms](https://docs.ashbyhq.com/application-forms)
  documents text, phone, email, date, location, URL, resume, and repeatable
  education history fields.
- [SmartRecruiters candidate API](https://developers.smartrecruiters.com/reference/createcandidate-1)
  documents candidate contact, location, web, education, experience, resume,
  attachments, answers, and consent data.
- [iCIMS Person Profile](https://developer-community.icims.com/applications/applicant-tracking/ats-data-models/person-profile)
  documents the standard candidate person-profile model and address/location
  data.
- [Workday recruiting privacy fields](https://www.workday.com/en-us/privacy/archive/recruiting-privacy-statement-20250402.html)
  confirms commonly collected skills, education, employment descriptions,
  roles/titles, languages, certifications, work authorization, security
  clearance, notice period, and work preferences.

These sources show why the core schema should be broad and normalized while
the browser agent still reads the live application form for employer-specific
questions and options. The parser never infers a candidate-only answer from a
resume or nationality.

## Verification contract

The upload response exposes `parser.agents`, `parser.catalog_size`,
`profile.attributes`, and proposed facts. A successful local fallback still
runs the catalog and validation agents; when `MISTRAL_API_KEY` is available,
the extraction agent sends the catalog and resume text to Mistral and then
runs the same deterministic boundary/date validation. Provider errors are
reported as warnings and never promote unreviewed model output to approved
facts.
`packages/domain/resume_attributes.py` and contains 197 fields across identity,
