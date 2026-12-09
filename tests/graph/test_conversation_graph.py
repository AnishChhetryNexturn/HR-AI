from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from langgraph.types import Command

from hr_ai.application.features.leave_request.tools import parse_leave_draft
from hr_ai.application.features.policy_qa.graph import build_graph as build_policy_qa_graph
from hr_ai.application.graph.main_graph import build_main_graph
from hr_ai.container import build_container
from hr_ai.domain.entities.employee import Employee
from hr_ai.domain.entities.holiday import Holiday
from hr_ai.domain.entities.leave import LeaveBalance
from hr_ai.domain.entities.policy import PolicyChunk
from hr_ai.domain.entities.policy_document import PolicyDocument
from hr_ai.domain.errors import NotFoundError
from hr_ai.infrastructure.llm.fake_llm import FakeLLM
from hr_ai.infrastructure.persistence.sqlite_employee_policy_store import SQLiteEmployeePolicyStore
from hr_ai.settings import Settings

ROOT = Path(__file__).parents[2]


def make_container(script: dict[str, str] | None = None):
    settings = Settings.from_yaml(ROOT / "config" / "app.yaml")
    container = build_container(settings)
    container.llm = FakeLLM(script)
    return container


@pytest.mark.parametrize(
    ("message", "expected_start", "expected_end"),
    [
        ("Do I have any LOP?", date(2026, 12, 25), date(2027, 1, 5)),
        ("Check LOP for September 2026", date(2026, 8, 25), date(2026, 9, 24)),
        ("How many LOP days this week?", date(2027, 1, 4), date(2027, 1, 5)),
        ("Check LOP for the first three days of January", date(2027, 1, 1), date(2027, 1, 3)),
    ],
)
def test_lop_checks_payroll_cycle(
    monkeypatch, message: str, expected_start: date, expected_end: date
) -> None:
    from hr_ai.application.features.attendance_status import graph as attendance_graph

    monkeypatch.setattr(
        attendance_graph, "current_attendance_time", lambda _: datetime(2027, 1, 5, tzinfo=UTC)
    )
    decision = (
        '{"operation":"attendance.lop","start_date":"2027-01-01","end_date":"2027-01-03"}'
        if "first three days" in message
        else '{"operation":"out_of_scope"}'
    )
    container = make_container({"router": decision})
    container.settings.adapters["llm_provider"] = "gemini"
    queried = []

    def get_absent_dates(employee_id: str, start: date, end: date) -> list[date]:
        queried.append((employee_id, start, end))
        return [start]

    container.attendance_repo = SimpleNamespace(get_absent_dates=get_absent_dates)
    graph = build_main_graph(container)
    result = graph.invoke(
        {"employee_id": "E1001", "message": message},
        {"configurable": {"thread_id": "lop-payroll-cycle"}},
    )
    assert queried == [("E1001", expected_start, expected_end)]
    assert result["absent_dates"] == [expected_start.isoformat()]
    cutoff = expected_end.replace(day=26).strftime("%d %b %Y")
    assert f"{cutoff}, 11:59 PM" in result["response"]


def test_routes_policy_question_with_citation(zoho_policy_catalog) -> None:
    container = zoho_policy_catalog(make_container(), imported=True)
    graph = build_main_graph(container)
    result = graph.invoke(
        {"employee_id": "E1001", "message": "What is the medical leave policy?"},
        {"configurable": {"thread_id": "policy-test"}},
    )
    assert result["intent"] == "policy_qa"
    assert "ml_pl.md" in result["response"]


@pytest.mark.parametrize(
    ("message", "title", "url"),
    [
        (
            "Where is the reimbursement form?",
            "Reimbursement form",
            "https://people.zoho.in/nexturn/zp#forms/reimbursement",
        ),
        (
            "Link to certification reimbursement",
            "Certification reimbursement",
            "https://people.zoho.in/nexturn/zp#forms/certification",
        ),
    ],
)
def test_compensation_resource_requests_return_configured_links(
    tmp_path: Path, message: str, title: str, url: str
) -> None:
    container = make_container({"router": '{"operation":"zoho.open","destination_id":"example"}'})
    container.settings.adapters["llm_provider"] = "gemini"
    container.employee_repo = SimpleNamespace(
        get_employee=lambda employee_id: Employee(
            employee_id=employee_id,
            name="Test Employee",
            email="test@example.com",
            department="Engineering",
            job_title="Engineer",
        )
    )
    (tmp_path / "intents.yaml").write_text(
        (ROOT / "config" / "intents.yaml").read_text(encoding="utf-8"), encoding="utf-8"
    )
    (tmp_path / "compensation_resources.yaml").write_text(
        f"resources:\n  - id: example\n    title: {title}\n    url: {url}\n",
        encoding="utf-8",
    )
    container.config_dir = tmp_path
    graph = build_main_graph(container)
    result = graph.invoke(
        {"employee_id": "E1001", "message": message},
        {"configurable": {"thread_id": "compensation-resource-test"}},
    )
    assert result["intent"] == "compensation_resources"
    assert f"[**{title}**]({url})" in result["response"]
    assert "contact HR" in result["response"]
    assert [role for role, _ in container.llm.calls] == ["router"]
    assert title in container.llm.calls[0][1]
    assert url not in container.llm.calls[0][1]


@pytest.mark.parametrize(
    "message",
    [
        "update the phone number of anish chhetry",
        "show Priya's attendance",
        "apply leave on behalf of another employee",
        "show the leave balance for employee 42",
    ],
)
def test_other_employee_requests_get_explicit_permission_message(message: str) -> None:
    container = make_container()
    result = build_main_graph(container).invoke(
        {"employee_id": "E1001", "message": message},
        {"configurable": {"thread_id": "other-employee"}},
    )
    assert result["intent"] == "out_of_scope"
    assert "another employee's details" in result["response"]
    assert "is not permitted" in result["response"]
    assert not container.llm.calls


def test_out_of_scope_request_is_refused() -> None:
    container = make_container()
    graph = build_main_graph(container)
    result = graph.invoke(
        {"employee_id": "E1001", "message": "Tell me a joke about space."},
        {"configurable": {"thread_id": "refusal-test"}},
    )
    assert result["intent"] == "out_of_scope"
    assert "supported HR topics" in result["response"]


def test_unknown_router_result_is_routed_to_out_of_scope() -> None:
    container = make_container({"router": "unregistered_feature"})
    graph = build_main_graph(container)
    result = graph.invoke(
        {"employee_id": "E1001", "message": "What is the medical leave policy?"},
        {"configurable": {"thread_id": "unknown-intent-test"}},
    )
    assert result["intent"] == "out_of_scope"
    assert "supported HR topics" in result["response"]


def test_profile_update_requires_confirmation_before_write() -> None:
    container = make_container()
    graph = build_main_graph(container)
    config = {"configurable": {"thread_id": "profile-test"}}
    graph.invoke(
        {"employee_id": "E1001", "message": "update phone to +1-202-555-0111"},
        config,
    )
    snapshot = graph.get_state(config)
    assert snapshot.tasks[0].interrupts
    assert container.employee_repo.get_employee("E1001").attributes["phone"] == "+1-555-0101"
    completed = graph.invoke(Command(resume=True), config)
    assert container.employee_repo.get_employee("E1001").attributes["phone"] == "+1-202-555-0111"
    assert "**Previous** — +1-555-0101" in completed["response"]
    assert "**Updated** — +1-202-555-0111" in completed["response"]
    assert len(container.auditor.events) == 1


def test_reporting_lead_partial_name_then_confirmation_keeps_selected_id() -> None:
    container = make_container()
    container.settings.adapters["llm_provider"] = "gemini"
    container.llm = FakeLLM({"router": '{"operation":"profile.update","field":"project_lead"}'})
    employee = container.employee_repo.get_employee("E1001")
    options = {"1001": "804 - Aryan - Raj", "1002": "805 - Aryan - Sharma"}
    submitted = []
    container.employee_repo = SimpleNamespace(
        get_employee=lambda _: employee,
        get_reporting_lead_options=lambda *_: options.copy(),
        update_profile=lambda _, changes: submitted.append(changes) or employee,
    )
    graph = build_main_graph(container)
    config = {"configurable": {"thread_id": "reporting-lead-test"}}

    result = graph.invoke(
        {"employee_id": "E1001", "message": "update my project lead to Ari"}, config
    )
    assert "Check the spelling" in result["response"]
    result = graph.invoke({"employee_id": "E1001", "message": "Ary"}, config)
    assert all(label in result["response"] for label in options.values())
    graph.invoke({"employee_id": "E1001", "message": "Ary Ra"}, config)
    preview = graph.get_state(config).tasks[0].interrupts[0].value
    assert preview["changes"] == {"project_lead": options["1001"]}
    assert submitted == []
    options["1003"] = "806 - Arya - Rao"
    graph.invoke(Command(resume=True), config)
    assert submitted == [{"project_lead": "1001"}]


def test_low_confidence_policy_refuses_without_answer_or_verifier_call() -> None:
    container = make_container()
    container.policy_document_source = SimpleNamespace(list_documents=lambda _employee_id: [])
    graph = build_main_graph(container)
    result = graph.invoke(
        {"employee_id": "E1001", "message": "What is the medical leave policy?"},
        {"configurable": {"thread_id": "low-confidence-test"}},
    )
    assert result["intent"] == "policy_qa"
    assert [role for role, _ in container.llm.calls] == ["router"]


def test_policy_answer_without_exact_citation_is_refused(zoho_policy_catalog) -> None:
    container = zoho_policy_catalog(
        make_container(
            {"answer": "The policy provides leave. See ml_pl.md.", "verifier": "supported"}
        ),
        imported=True,
    )
    graph = build_main_graph(container)
    result = graph.invoke(
        {"employee_id": "E1001", "message": "What is the medical leave policy?"},
        {"configurable": {"thread_id": "missing-citation-test"}},
    )
    assert result["citations"] == []
    assert "supported HR topics" in result["response"]
    assert [role for role, _ in container.llm.calls] == [
        "router",
        "answer",
        "verifier",
        "answer",
        "verifier",
    ]


def test_policy_answer_rejected_by_verifier_is_refused(zoho_policy_catalog) -> None:
    container = zoho_policy_catalog(
        make_container(
            {"answer": "The policy provides leave. [ml_pl.md]", "verifier": "unsupported"}
        ),
        imported=True,
    )
    graph = build_main_graph(container)
    result = graph.invoke(
        {"employee_id": "E1001", "message": "What is the medical leave policy?"},
        {"configurable": {"thread_id": "unsupported-answer-test"}},
    )
    assert result["citations"] == []
    assert "supported HR topics" in result["response"]


def test_policy_follow_up_uses_conversation_context(zoho_policy_catalog) -> None:
    container = zoho_policy_catalog(make_container(), imported=True)
    graph = build_main_graph(container)
    config = {"configurable": {"thread_id": "policy-follow-up-test"}}
    graph.invoke(
        {"employee_id": "E1001", "message": "What is the medical leave policy?"},
        config,
    )
    follow_up = graph.invoke({"message": "Tell me more."}, config)
    assert follow_up["intent"] == "policy_qa"
    assert follow_up["citations"]


def test_policy_retrieval_does_not_mix_long_history_into_direct_question(
    zoho_policy_catalog,
) -> None:
    container = zoho_policy_catalog(make_container(), imported=True)
    queries: list[str] = []
    container.employee_policy_store.retrieve = lambda employee_id, query, limit, *, document_ids: (
        queries.append(query)
        or [
            PolicyChunk(
                chunk_id="certification",
                text="Certification policy.",
                source="cert.md",
                score=0.9,
            )
        ]
    )
    graph = build_policy_qa_graph(container)
    question = "What is the certification polocy?"

    graph.invoke(
        {
            "message": question,
            "employee_id": "E1001",
            "conversation": [
                {"role": "user", "content": "Please tell me about a different HR policy."},
                {"role": "assistant", "content": "I can help with that."},
            ],
        },
    )

    assert queries == [question]


def test_sync_files_chat_command_imports_only_selected_files(tmp_path: Path) -> None:
    container = make_container()
    container.employee_policy_store = SQLiteEmployeePolicyStore(tmp_path / "policy.sqlite3")
    document = PolicyDocument(
        document_id="certification",
        name="Certification Policy.md",
        source="zoho_people",
        updated_at=datetime.now(UTC),
    )
    other = document.model_copy(update={"document_id": "travel", "name": "Travel Policy.md"})
    container.policy_document_source = SimpleNamespace(
        list_documents=lambda _employee_id: [document, other],
        read_text=lambda _employee_id, _document_id: "Certification policy details.",
    )
    graph = build_main_graph(container)
    config = {"configurable": {"thread_id": "sync-files-command-test"}}

    graph.invoke(
        {"employee_id": "E1001", "message": "sync files"},
        config,
    )

    snapshot = graph.get_state(config)
    assert snapshot.values["intent"] == "policy_documents"
    assert snapshot.tasks[0].interrupts[0].value == {
        "kind": "policy_sync_confirmation",
        "documents": ["Certification Policy.md", "Travel Policy.md"],
        "files": [
            {"id": "certification", "name": "Certification Policy.md"},
            {"id": "travel", "name": "Travel Policy.md"},
        ],
    }
    assert not container.employee_policy_store.imported_document_ids("E1001")
    graph.invoke(Command(resume={"approved": True, "document_ids": ["certification"]}), config)
    assert container.employee_policy_store.imported_document_ids("E1001") == {"certification"}
    listed = graph.invoke({"employee_id": "E1001", "message": "list policy files"}, config)
    assert "Certification Policy.md · Imported" in listed["response"]
    assert "Travel Policy.md · Ready to import" in listed["response"]


@pytest.mark.parametrize("message", ["list the files available", "list the policy files available"])
def test_available_files_phrasing_routes_without_llm(tmp_path: Path, message: str) -> None:
    container = make_container({"router": "out_of_scope"})
    container.employee_policy_store = SQLiteEmployeePolicyStore(tmp_path / "policy.sqlite3")
    container.policy_document_source = SimpleNamespace(list_documents=lambda _employee_id: [])
    result = build_main_graph(container).invoke(
        {"employee_id": "E1001", "message": message},
        {"configurable": {"thread_id": "available-files-test"}},
    )
    assert result["intent"] == "policy_documents"
    assert result["response"] == "No policy documents are available to you."


@pytest.mark.parametrize(
    ("name", "supported", "expected"),
    [
        ("Certification Policy.pdf", True, "haven't been imported yet"),
        ("Certification Policy.doc", False, "formats can't be imported"),
        ("Travel Policy.pdf", True, "matching filename"),
    ],
)
def test_missing_policy_answer_explains_file_availability(
    tmp_path: Path, name: str, supported: bool, expected: str
) -> None:
    container = make_container()
    container.employee_policy_store = SQLiteEmployeePolicyStore(tmp_path / "policy.sqlite3")
    container.policy_document_source = SimpleNamespace(
        list_documents=lambda _employee_id: [
            PolicyDocument(
                document_id="file",
                name=name,
                supported=supported,
                source="zoho_people",
                updated_at=datetime.now(UTC),
            )
        ],
    )
    result = build_policy_qa_graph(container).invoke(
        {"employee_id": "E1001", "message": "What is our certification policy?"}
    )
    assert expected in result["response"]
    assert result["citations"] == []


@pytest.mark.parametrize("imported", [False, True])
def test_named_policy_takes_precedence_over_previous_topic(tmp_path: Path, imported: bool) -> None:
    container = make_container()
    store = SQLiteEmployeePolicyStore(tmp_path / "policy.sqlite3")
    container.employee_policy_store = store
    documents = [
        PolicyDocument(
            document_id=topic,
            name=f"NexTurn_{topic}_Policy_India.pdf",
            source="zoho_people",
            updated_at=datetime.now(UTC),
        )
        for topic in ("Certification", "Bereavement")
    ]
    container.policy_document_source = SimpleNamespace(
        list_documents=lambda _employee_id: documents
    )
    store.replace_documents(
        "E1001",
        {
            doc.document_id: [
                PolicyChunk(
                    chunk_id=doc.document_id,
                    source=doc.name,
                    text=f"This policy describes {doc.document_id} requirements.",
                    score=0,
                )
            ]
            for doc in (documents if imported else documents[:1])
        },
    )
    result = build_policy_qa_graph(container).invoke(
        {
            "employee_id": "E1001",
            "message": "tell me about Bereavement_Policy",
            "conversation": [{"role": "user", "content": "What is the Certification policy?"}],
        }
    )
    if imported:
        assert result["citations"] == [documents[1].name]
    else:
        assert "haven't been imported yet" in result["response"]
        assert documents[1].name in result["response"]
        assert result["citations"] == []


def test_general_leave_question_identifies_unimported_leave_policy(tmp_path: Path) -> None:
    container = make_container({"router": "out_of_scope"})
    store = SQLiteEmployeePolicyStore(tmp_path / "policy.sqlite3")
    container.employee_policy_store = store
    documents = [
        PolicyDocument(
            document_id=name, name=name, source="zoho_people", updated_at=datetime.now(UTC)
        )
        for name in ("NexTurn_Bereavement_Policy_India.pdf", "LEAVE POLICY-Final.pdf")
    ]
    container.policy_document_source = SimpleNamespace(list_documents=lambda _: documents)
    store.replace_documents(
        "E1001",
        {
            documents[0].document_id: [
                PolicyChunk(
                    chunk_id="bereavement",
                    source=documents[0].name,
                    text="Bereavement leave policies describe time off.",
                    score=0,
                )
            ],
        },
    )
    result = build_main_graph(container).invoke(
        {"employee_id": "E1001", "message": "tell me about leave policies"},
        {"configurable": {"thread_id": "general-leave-policy"}},
    )
    assert result["intent"] == "policy_qa"
    assert "LEAVE POLICY-Final.pdf" in result["response"]
    assert "haven't been imported yet" in result["response"]
    assert result["citations"] == []


def test_first_turn_leave_policy_retries_failed_verification(zoho_policy_catalog, monkeypatch):
    container = zoho_policy_catalog(make_container({"router": "out_of_scope"}), imported=True)
    verdicts = iter([False, True])
    monkeypatch.setattr(
        "hr_ai.application.features.policy_qa.graph.verify_answer", lambda *_: next(verdicts)
    )
    result = build_main_graph(container).invoke(
        {"employee_id": "E1001", "message": "tell me about leave policy"},
        {"configurable": {"thread_id": "first-turn-leave-policy"}},
    )
    assert result["intent"] == "policy_qa"
    assert "leave.md" in result["citations"]
    prompts = [prompt for role, prompt in container.llm.calls if role == "answer"]
    assert len(prompts) == 2
    assert "previous draft failed verification" in prompts[1]


def test_policy_answer_with_unrecognized_verdict_is_refused(zoho_policy_catalog) -> None:
    container = zoho_policy_catalog(
        make_container({"answer": "The policy provides leave. [ml_pl.md]", "verifier": "probably"}),
        imported=True,
    )
    graph = build_main_graph(container)
    result = graph.invoke(
        {"employee_id": "E1001", "message": "What is the medical leave policy?"},
        {"configurable": {"thread_id": "invalid-verdict-test"}},
    )
    assert result["citations"] == []
    assert "supported HR topics" in result["response"]


def test_certification_question_reaches_policy_lookup(tmp_path: Path) -> None:
    container = make_container({"router": "out_of_scope"})
    container.settings.adapters["llm_provider"] = "gemini"
    container.employee_policy_store = SQLiteEmployeePolicyStore(tmp_path / "policy.sqlite3")
    document = PolicyDocument(
        document_id="certification",
        name="NexTurn_Certification_Policy_India.pdf",
        source="zoho_people",
        updated_at=datetime.now(UTC),
    )
    container.policy_document_source = SimpleNamespace(list_documents=lambda _: [document])
    result = build_main_graph(container).invoke(
        {"employee_id": "E1001", "message": "tell me about certification policy"},
        {"configurable": {"thread_id": "certification-policy-routing"}},
    )
    assert result["intent"] == "policy_qa"
    assert document.name in result["response"]
    assert "haven't been imported yet" in result["response"]


@pytest.mark.parametrize(
    ("workbook_name", "imported"),
    [
        ("Technical Certification List Revised 30-03-2026.xlsx", True),
        ("Learning Register.xlsx", True),
        ("Certification Catalog 2027.xlsx", False),
    ],
)
def test_certification_course_questions_use_only_the_workbook(
    tmp_path: Path, workbook_name: str, imported: bool
) -> None:
    policy = PolicyDocument(
        document_id="policy",
        name="Certification Policy.pdf",
        source="zoho_people",
        updated_at=datetime.now(UTC),
    )
    workbook = policy.model_copy(update={"document_id": "catalog", "name": workbook_name})
    container = make_container(
        {
            "router": '{"operation":"out_of_scope"}',
            "answer": f"The workbook lists Azure Fundamentals [{workbook_name}].",
            "verifier": "supported",
        }
    )
    container.settings.adapters["llm_provider"] = "gemini"
    container.employee_policy_store = SQLiteEmployeePolicyStore(tmp_path / "policy.sqlite3")
    container.policy_document_source = SimpleNamespace(list_documents=lambda _: [policy, workbook])
    documents = {
        "policy": [
            PolicyChunk(
                chunk_id="policy-0",
                source=policy.name,
                text="Certification course list: read the approved catalog.",
                score=0,
            )
        ],
    }
    if imported:
        documents["catalog"] = [
            PolicyChunk(
                chunk_id="catalog-0",
                source="Technical Certification List Revised 30-03-2026.xlsx",
                text="Worksheet Cloud, row 2: Azure Fundamentals",
                score=0,
            )
        ]
    container.employee_policy_store.replace_documents("E1001", documents)
    result = build_main_graph(container).invoke(
        {"employee_id": "E1001", "message": "List the certification courses we have"},
        {"configurable": {"thread_id": "certification-catalog"}},
    )
    assert result["intent"] == "policy_qa"
    if imported:
        assert result["citations"] == [workbook_name]
        answer_prompt = next(prompt for role, prompt in container.llm.calls if role == "answer")
        assert "Azure Fundamentals" in answer_prompt
        assert policy.name not in answer_prompt
    else:
        assert workbook_name in result["response"]
        assert "hasn't been imported" in result["response"]
        assert not result["citations"]


def test_aws_certification_catalog_returns_all_matching_rows(tmp_path: Path) -> None:
    workbook_name = "Technical Certification List Revised 30-03-2026.xlsx"
    catalog = PolicyDocument(
        document_id="catalog",
        name=workbook_name,
        source="zoho_people",
        updated_at=datetime.now(UTC),
    )
    aws_names = [
        "AWS Certified AI Practitioner",
        "AWS Certified Machine Learning Specialty",
        "AWS Certified Cloud Practitioner",
        "AWS Certified Solutions Architect Associate",
        "AWS Certified Developer Associate",
        "AWS Certified Data Engineer Associate",
        "AWS Certified Security Specialty",
    ]
    container = SimpleNamespace(
        config_dir=ROOT / "config",
        retrieval_rules=SimpleNamespace(minimum_score=0.2, result_limit=4),
        employee_policy_store=SQLiteEmployeePolicyStore(tmp_path / "policy.sqlite3"),
        policy_document_source=SimpleNamespace(list_documents=lambda _: [catalog]),
        llm=FakeLLM(),
    )
    chunks = [
        PolicyChunk(
            chunk_id=f"catalog-{index}",
            source=workbook_name,
            text=(
                f"Worksheet Certifications, row {index + 2}: Certification: {name} | Provider: AWS"
            ),
            score=0,
        )
        for index, name in enumerate(aws_names)
    ]
    chunks[0] = PolicyChunk(
        chunk_id="catalog-0",
        source=workbook_name,
        text=(
            "Worksheet Certifications, row 2: AWS | Developer | AWS Certified AI Practitioner "
            "| CNE | P1 | P1 | P2 | 100.0 | 8300.0 | One attempt only "
            "| 3 years from date of certification | AWS Platform |  | **https:** "
            "//aws.amazon.com/certification/ai-practitioner/ First populated row: "
            "Category/ Skill · Role · Certification Name · Vertical · 0-5 years "
            "· 5-10 years · 10+ years · Cost · Duration · "
            "Details (Retake attempts, cost of each retake) · Validity · Channel "
            "· Additional Details · Link"
        ),
        score=0,
    )
    chunks.append(
        PolicyChunk(
            chunk_id="catalog-9",
            source=workbook_name,
            text="Worksheet Certifications, row 10: Certification: Azure Fundamentals",
            score=0,
        )
    )
    container.employee_policy_store.replace_documents("E1001", {"catalog": chunks})

    # Ordinary policy searches retain the configured four-result cap.
    assert (
        len(container.employee_policy_store.retrieve("E1001", "AWS", 4, document_ids={"catalog"}))
        == 4
    )

    result = build_policy_qa_graph(container).invoke(
        {"employee_id": "E1001", "message": "list all AWS certifications"}
    )

    assert not container.llm.calls
    assert all(name in result["response"] for name in aws_names)
    assert "Azure Fundamentals" not in result["response"]
    assert result["citations"] == [workbook_name]
    assert result["response"].count(f"[{workbook_name}]") == 1
    assert result["response"].count("### AWS Certified") == len(aws_names)
    assert result["response"].count("\n\n---\n\n") == len(aws_names) - 1
    assert "### AWS Certified AI Practitioner\n" in result["response"]
    assert "**Role:** Developer" in result["response"]
    assert "**Cost:** 100.0" in result["response"]
    assert (
        "**Experience levels:** 0-5 years: P1 · 5-10 years: P1 · 10+ years: P2"
        in result["response"]
    )
    assert "First populated row" not in result["response"]
    assert "https://aws.amazon.com/certification/ai-practitioner/" in result["response"]


def test_core_feature_plugins_run_with_mock_data() -> None:
    container = make_container()
    graph = build_main_graph(container)
    queries = (
        ("Hello", "welcome"),
        ("Am I eligible for 2 days of annual leave?", "leave_eligibility"),
        ("Show my leave balance", "leave_data"),
        ("Update phone to +1-202-555-0199", "profile_update"),
        ("What is the medical leave policy?", "policy_qa"),
    )
    for index, (message, expected_intent) in enumerate(queries):
        config = {"configurable": {"thread_id": f"feature-{index}"}}
        result = graph.invoke(
            {"employee_id": "E1001", "message": message},
            config,
        )
        if expected_intent == "profile_update":
            snapshot = graph.get_state(config)
            assert snapshot.tasks[0].interrupts
            result = graph.invoke(Command(resume=True), config)
        assert result["intent"] == expected_intent
        assert result["response"].strip()


def test_leave_data_response_is_readable_and_does_not_expose_json() -> None:
    container = make_container()
    graph = build_main_graph(container)
    result = graph.invoke(
        {"employee_id": "E1001", "message": "Show my leave balance"},
        {"configurable": {"thread_id": "readable-leave-balance"}},
    )

    assert "**5 days available**" in result["response"]
    response = result["response"].replace("**", "")
    assert result["intent"] == "leave_data"
    assert "Your leave balances:" in response
    assert "Bereavement: 0 days available (0 days used)" in response
    assert "Personal: 5 days available (1 day used)" in response
    assert "Annual: 12 days available (6 days used)" in response
    assert "Compensatory Off: 0 days available (0 days used)" in response
    assert "Optional Holiday: 0 days available (0 days used)" in response
    assert "Leave requests on record" not in response
    requests = graph.invoke(
        {"employee_id": "E1001", "message": "Show my leave requests"},
        {"configurable": {"thread_id": "readable-leave-balance"}},
    )["response"]
    assert "Your leave balances" not in requests
    assert "Annual: 2 days requested, Dec 10, 2026 to Dec 11, 2026" in requests
    assert "Status: **" in requests
    assert '"balances"' not in response


def test_direct_profile_update_example_routes_without_llm() -> None:
    container = make_container()
    graph = build_main_graph(container)
    result = graph.invoke(
        {"employee_id": "E1001", "message": "update my phone number"},
        {"configurable": {"thread_id": "direct-profile-update"}},
    )

    assert result["intent"] == "profile_update"
    assert result["response"] == "What is your new **personal mobile number**?"
    assert not result.get("interrupts")
    assert container.llm.calls == []


def test_phone_update_phrase_pauses_for_confirmation_before_writing() -> None:
    container = make_container()
    graph = build_main_graph(container)
    config = {"configurable": {"thread_id": "direct-phone-update"}}
    graph.invoke(
        {"employee_id": "E1001", "message": "update phone to +1-202-555-0188"},
        config,
    )

    snapshot = graph.get_state(config)
    assert snapshot.values["intent"] == "profile_update"
    assert snapshot.tasks[0].interrupts[0].value["changes"] == {"phone": "+1-202-555-0188"}
    assert container.employee_repo.get_employee("E1001").attributes["phone"] == "+1-555-0101"
    assert container.llm.calls == []


def test_welcome_lists_available_actions_without_script_placeholders() -> None:
    container = make_container()
    result = build_main_graph(container).invoke(
        {"employee_id": "E1001", "message": "What can you help me with?"},
        {"configurable": {"thread_id": "welcome-capabilities"}},
    )

    assert result["intent"] == "welcome"
    assert "- **Apply for leave**" in result["response"]
    assert "- **Attendance**" not in result["response"]
    assert "[Employee Name]" not in result["response"]


def test_common_greetings_get_welcome_and_capabilities_without_llm_routing() -> None:
    container = make_container()
    graph = build_main_graph(container)

    for index, message in enumerate(("hi", "hey", "good morning", "how are you?")):
        result = graph.invoke(
            {"employee_id": "E1001", "message": message},
            {"configurable": {"thread_id": f"greeting-{index}"}},
        )

        assert result["intent"] == "welcome"
        first_name = container.employee_repo.get_employee("E1001").name.split()[0]
        assert result["response"].startswith(f"Hi, **{first_name}**!")
        assert "answer HR policy questions" not in result["response"]
        assert "**Holidays**" in result["response"]
        assert "What would you like help with?" in result["response"]

    assert container.llm.calls == []


def test_optional_holiday_lookup_filters_public_holidays() -> None:
    container = make_container()

    def list_holidays(employee_id: str, start: date, end: date) -> list[Holiday]:
        assert employee_id == "E1001"
        assert (start, end) == (date(2027, 2, 1), date(2027, 2, 28))
        return [
            Holiday(date(2027, 2, 5), "Public Holiday", optional=False),
            Holiday(date(2027, 2, 8), "Optional Holiday", optional=True),
        ]

    container.leave_repo.list_holidays = list_holidays
    result = build_main_graph(container).invoke(
        {"employee_id": "E1001", "message": "List optional holidays in February 2027"},
        {"configurable": {"thread_id": "optional-holidays"}},
    )
    assert result["intent"] == "holidays"
    assert "2027-02-08" in result["response"]
    assert "2027-02-05" not in result["response"]


@pytest.mark.parametrize("year_phrase", ["for year 2026", "of 2026", "2026"])
def test_optional_holiday_lookup_uses_full_requested_year(year_phrase: str) -> None:
    container = make_container()

    def list_holidays(employee_id: str, start: date, end: date) -> list[Holiday]:
        assert employee_id == "E1001"
        assert (start, end) == (date(2026, 1, 1), date(2026, 12, 31))
        return [Holiday(date(2026, 2, 8), "Optional Holiday", optional=True)]

    container.leave_repo.list_holidays = list_holidays
    result = build_main_graph(container).invoke(
        {"employee_id": "E1001", "message": f"Show me the list of optional holidays {year_phrase}"},
        {"configurable": {"thread_id": "optional-holidays-year"}},
    )
    assert "2026-01-01 through 2026-12-31" in result["response"]
    assert "2026-02-08" in result["response"]


def test_optional_holiday_lookup_asks_to_correct_incomplete_year() -> None:
    container = make_container()

    def list_holidays(*args) -> list[Holiday]:
        pytest.fail("An incomplete year must be clarified before looking up holidays")

    container.leave_repo.list_holidays = list_holidays
    result = build_main_graph(container).invoke(
        {"employee_id": "E1001", "message": "Show me the list of optional holidays of 226"},
        {"configurable": {"thread_id": "optional-holidays-invalid-year"}},
    )
    assert "Enter a four-digit year" in result["response"]


def test_leave_eligibility_response_uses_plain_language() -> None:
    container = make_container()
    result = build_main_graph(container).invoke(
        {"employee_id": "E1001", "message": "Am I eligible for 2 days of annual leave?"},
        {"configurable": {"thread_id": "plain-leave-eligibility"}},
    )

    assert result["intent"] == "leave_eligibility"
    assert "enough Earned Leave for 2 day(s)" in result["response"]
    assert not result["response"].startswith("{")


@pytest.mark.parametrize(
    "message",
    [
        "Am I eligible for 20 days of earned leave?",
        "Can you check if I have enough earned leave for a 20-day request?",
    ],
)
def test_personal_leave_eligibility_does_not_route_to_policy_search(message: str) -> None:
    container = make_container({"router": '{"operation":"policy.answer"}'})
    container.settings.adapters["llm_provider"] = "gemini"
    result = build_main_graph(container).invoke(
        {"employee_id": "E1001", "message": message},
        {"configurable": {"thread_id": "personal-eligibility"}},
    )
    assert result["intent"] == "leave_eligibility"
    assert "don't have enough Earned Leave for 20 day(s)" in result["response"]
    assert [role for role, _prompt in container.llm.calls] == ["router"]


def test_chat_leave_parser_handles_abbreviated_month_ranges() -> None:
    container = make_container()
    draft = parse_leave_draft("Apply for annual leave Nov 26-27, 2026", container)

    assert draft.clarification is None
    assert [day.leave_date for day in draft.days] == [date(2026, 11, 26), date(2026, 11, 27)]

    separate_dates = parse_leave_draft(
        "Annual leave on 2026-12-14 and 2026-12-16",
        container,
    )
    assert separate_dates.clarification is None
    assert [day.leave_date for day in separate_dates.days] == [
        date(2026, 12, 14),
        date(2026, 12, 16),
    ]

    for message in (
        "Annual leave Dec 14th-16th, 2026",
        "Annual leave 14th to 16th December 2026",
    ):
        ordinal_range = parse_leave_draft(message, container)
        assert ordinal_range.clarification is None
        assert [day.leave_date for day in ordinal_range.days] == [
            date(2026, 12, 14),
            date(2026, 12, 15),
            date(2026, 12, 16),
        ]


def test_chat_leave_request_accepts_ordinal_date_follow_up(monkeypatch) -> None:
    monkeypatch.setattr(
        "hr_ai.application.features.leave_request.tools._organization_today",
        lambda _services: date(2026, 11, 26),
    )
    container = make_container()
    graph = build_main_graph(container)
    config = {"configurable": {"thread_id": "ordinal-date-follow-up"}}
    initial = graph.invoke(
        {"employee_id": "E1001", "message": "Apply for annual leave"},
        config,
    )
    assert "What date or date range" in initial["response"]
    router_call_count = sum(role == "router" for role, _prompt in container.llm.calls)

    result = graph.invoke({"message": "4th december"}, config)
    snapshot = graph.get_state(config)

    assert result["intent"] == "leave_request"
    assert snapshot.tasks[0].interrupts[0].value["start_date"] == "2026-12-04"
    assert snapshot.tasks[0].interrupts[0].value["end_date"] == "2026-12-04"
    assert sum(role == "router" for role, _prompt in container.llm.calls) == router_call_count


def test_chat_leave_request_collects_details_and_requires_confirmation() -> None:
    container = make_container()
    graph = build_main_graph(container)
    config = {"configurable": {"thread_id": "chat-leave-request"}}
    start = date.today() + timedelta(days=7)
    while start.weekday() >= 5:
        start += timedelta(days=1)

    first = graph.invoke(
        {"employee_id": "E1001", "message": "Apply my leave"},
        config,
    )
    assert "leave type and date" in first["response"]
    assert len(container.leave_repo.get_requests("E1001")) == 1

    second = graph.invoke({"message": f"Annual leave on {start.isoformat()} half day"}, config)
    assert "first-half" in second["response"]

    graph.invoke({"message": "first half"}, config)
    snapshot = graph.get_state(config)
    confirmation = snapshot.tasks[0].interrupts[0].value
    assert confirmation["kind"] == "leave_request_confirmation"
    assert confirmation["requested_days"] == 0.5
    assert len(container.leave_repo.get_requests("E1001")) == 1

    completed = graph.invoke(
        Command(resume={"approved": True, "expected_days": confirmation["days"]}),
        config,
    )
    assert "submitted for approval" in completed["response"]
    assert len(container.leave_repo.get_requests("E1001")) == 2
    assert container.auditor.events[-1].action == "leave_request_submitted"
    reference = completed["last_submitted_request"]["id"]
    container.llm = FakeLLM({"router": '{"intent":"request_status"}'})
    result = graph.invoke({"message": "How is the one I just sent progressing?"}, config)
    assert result["intent"] == "request_status"
    assert result["response"] == f"Leave request **{reference}** is currently **SUBMITTED**."
    assert not graph.get_state(config).tasks
    assert len(container.leave_repo.get_requests("E1001")) == 2


def test_chat_directs_live_punch_requests_to_zoho() -> None:
    container = make_container()
    graph = build_main_graph(container)
    config = {"configurable": {"thread_id": "chat-attendance"}}

    for message in (
        "Check me in",
        "Check me out",
        "can you check in on zoho for me",
        "could you check me out on Zoho",
    ):
        result = graph.invoke({"employee_id": "E1001", "message": message}, config)
        assert result["intent"] == "out_of_scope"
        assert "open **Attendance** in **Zoho People**" in result["response"]
        assert "Am I checked in?" in result["response"]
        assert not graph.get_state(config).tasks
    assert container.llm.calls == []


def test_gemini_structured_draft_keeps_date_for_leave_type_follow_up(monkeypatch) -> None:
    monkeypatch.setattr(
        "hr_ai.application.features.leave_request.tools._organization_today",
        lambda _services: date(2026, 11, 28),
    )
    container = make_container({"router": '{"operation":"leave.apply","dates":["2026-11-30"]}'})
    container.settings.adapters["llm_provider"] = "gemini"
    graph = build_main_graph(container)
    config = {"configurable": {"thread_id": "gemini-leave-date"}}
    result = graph.invoke(
        {"employee_id": "E1001", "message": "apply a leave for day after tommorow"},
        config,
    )
    assert "**Nov 30, 2026**" in result["response"]
    assert "Which leave type" in result["response"]
    assert len(container.llm.calls) == 1
    before = len(container.leave_repo.get_requests("E1001"))

    assert result["awaiting_detail"] == "leave_type"
    container.llm.scripted["router"] = (
        '{"operation":"leave.apply","leave_type":"Casual Leave","continue_draft":true}'
    )
    graph.invoke({"message": "casual"}, config)
    preview = graph.get_state(config).tasks[0].interrupts[0].value
    assert preview["kind"] == "leave_request_confirmation"
    assert preview["start_date"] == "2026-11-30"
    assert preview["leave_type"] == "Casual Leave"
    assert len(container.llm.calls) == 2
    assert len(container.leave_repo.get_requests("E1001")) == before


def test_model_leave_draft_recovers_from_unavailable_type() -> None:
    container = make_container(
        {"router": '{"operation":"leave.apply","leave_type":"leave","dates":["2026-12-04"]}'}
    )
    container.settings.adapters["llm_provider"] = "gemini"
    get_balance = container.leave_repo.get_balance

    def balance(employee_id, leave_type):
        if leave_type == "personal":
            raise NotFoundError("Casual leave is unavailable")
        return get_balance(employee_id, leave_type)

    container.leave_repo.get_balance = balance
    graph = build_main_graph(container)
    config = {"configurable": {"thread_id": "leave-type-recovery"}}
    initial = graph.invoke({"employee_id": "E1001", "message": "apply leave for 4 dec"}, config)
    assert "Which leave type" in initial["response"]
    assert "don't support" not in initial["response"]

    container.llm.scripted["router"] = '{"operation":"leave.apply","leave_type":"casual"}'
    missing = graph.invoke({"message": "casual"}, config)
    assert "**Casual Leave** isn't available" in missing["response"]
    assert "Choose from Casual Leave" not in missing["response"]

    container.llm.scripted["router"] = '{"operation":"leave.apply","leave_type":"Earned Leave"}'
    graph.invoke({"message": "earned"}, config)
    preview = graph.get_state(config).tasks[0].interrupts[0].value
    assert preview["leave_type"] == "Earned Leave"
    assert preview["start_date"] == "2026-12-04"


def test_gemini_structured_draft_rejects_invalid_calendar_date(monkeypatch) -> None:
    monkeypatch.setattr(
        "hr_ai.application.features.leave_request.tools._organization_today",
        lambda _services: date(2026, 11, 28),
    )
    container = make_container({"router": '{"operation":"leave.apply","dates":["2026-11-31"]}'})
    container.settings.adapters["llm_provider"] = "gemini"
    graph = build_main_graph(container)
    config = {"configurable": {"thread_id": "invalid-gemini-leave-date"}}
    result = graph.invoke(
        {"employee_id": "E1001", "message": "apply for leave next week"},
        config,
    )
    assert "Which leave type and date(s)" in result["response"]
    assert not graph.get_state(config).tasks


def test_gemini_structured_profile_edit_keeps_value_and_requires_confirmation() -> None:
    container = make_container(
        {"router": ('{"operation":"profile.update","field":"address","value":"12 Cedar Lane"}')}
    )
    container.settings.adapters["llm_provider"] = "gemini"
    graph = build_main_graph(container)
    config = {"configurable": {"thread_id": "gemini-profile-preview"}}
    before = container.employee_repo.get_employee("E1001")
    graph.invoke(
        {"employee_id": "E1001", "message": "My new mailing address is 12 Cedar Lane"},
        config,
    )
    preview = graph.get_state(config).tasks[0].interrupts[0].value
    assert preview["kind"] == "profile_update_confirmation"
    assert preview["changes"] == {"address": "12 Cedar Lane"}
    assert container.employee_repo.get_employee("E1001") == before


def test_optional_holiday_application_reaches_confirmation_in_chat() -> None:
    container = make_container()

    def list_holidays(employee_id: str, start: date, end: date) -> list[Holiday]:
        assert employee_id == "E1001"
        assert (start, end) == (date(2027, 1, 1), date(2027, 12, 31))
        return [
            Holiday(date(2027, 2, 5), "Public Holiday", optional=False),
            Holiday(date(2027, 2, 8), "Optional Holiday", optional=True),
        ]

    container.leave_repo.list_holidays = list_holidays
    container.leave_repo.get_balance = lambda employee_id, leave_type: LeaveBalance(
        employee_id=employee_id, leave_type=leave_type, available_days=2
    )
    graph = build_main_graph(container)
    config = {"configurable": {"thread_id": "optional-holiday-application"}}
    result = graph.invoke(
        {"employee_id": "E1001", "message": "Apply for leave on 2027-02-05"}, config
    )
    assert "Optional Holiday" in result["response"]
    rejected = graph.invoke({"message": "optional holiday"}, config)
    assert "2027-02-08 · Optional Holiday" in rejected["response"]
    assert "Public Holiday" not in rejected["response"]
    assert not graph.get_state(config).tasks
    graph.invoke({"message": "2027-02-08"}, config)
    preview = graph.get_state(config).tasks[0].interrupts[0].value
    assert preview["kind"] == "leave_request_confirmation"
    assert preview["leave_type"] == "Optional Holiday"
    assert preview["start_date"] == "2027-02-08"
