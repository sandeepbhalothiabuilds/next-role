from types import SimpleNamespace

from apps.api.nextrole.services import calculated_experience, prior_employer_answer


def fact(value, identifier):
    return SimpleNamespace(value=value, id=identifier)


def test_total_experience_merges_overlapping_employment_periods():
    facts = {
        "experience.1.start_date": fact("2020-01", "start-1"),
        "experience.1.end_date": fact("2021-12", "end-1"),
        "experience.2.start_date": fact("2021-01", "start-2"),
        "experience.2.end_date": fact("2022-12", "end-2"),
    }
    years, months, evidence = calculated_experience(facts)
    assert (years, months) == (3, 0)
    assert set(evidence) == {"start-1", "end-1", "start-2", "end-2"}


def test_complete_work_history_answers_any_named_employer_without_company_switches():
    facts = {
        "employment.history_complete": fact("Yes", "complete"),
        "experience.1.employer": fact("Alpha Systems", "employer-1"),
        "experience.2.employer": fact("Beta Labs", "employer-2"),
    }
    assert prior_employer_answer("Have you worked for UST in the past?", facts)[0] == "No"
    assert prior_employer_answer("Have you worked at Alpha Systems before?", facts)[0] == "Yes"
