"""Field-scoped retrospective evidence; never a bar patch or execution permit."""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path

from factorlab.data.evidence import date, fail, json_bytes, require_hash, sha256, timestamp


SCHEMA = "P9_D01_MARKET_EVIDENCE_V1"
POLICY = "LAST_OBSERVED_RAW_CLOSE_CARRY_ON_CONFIRMED_SUSPENSION"
SAFETY = ("NO LIVE MONEY", "PIT_UNVERIFIED", "HFQ_UNVERIFIED", "FORMAL_ADMISSION_BLOCKED")
ST_EXECUTION_KNOWN = "EXECUTION_TIME_STATE_KNOWN"


@dataclass(frozen=True)
class EvidenceScope:
    """Caller-declared exact grants; not authorization inferred from sidecar claims."""
    allowed: frozenset
    scoped_suspensions: dict
    observation_dates: dict
    execution_security: str
    execution_notice_sha256: str
    execution_publication_date: str
    execution_keys: frozenset
    bounded_keys: frozenset
    candidate_keys: frozenset
    bounded_suspension_sha256: str
    bounded_start: str
    bounded_end_exclusive: str
    bounded_publication_time: str
    signal_cutoff: str
    standalone_carry_key: tuple
    standalone_carry_window: tuple


def _same(left, right):
    # JSON identities distinguish null, zero and false.
    return json_bytes(left) == json_bytes(right)


def _positive(value):
    if isinstance(value, bool) or value is None:
        fail("positive observed price required")
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        fail("invalid observed price: " + str(exc))
    if not result.is_finite() or result <= 0:
        fail("positive observed price required")
    return result


@dataclass(frozen=True)
class CandidateFact:
    security: str
    day: str
    field: str
    original_value: object
    candidate_value: object
    evidence_class: str
    document_sha256: str
    publication_time: str
    known_at_status: str
    verification_status: str
    consumption_scope: str
    limitation: str
    suspension_document_sha256: str | None = None


@dataclass(frozen=True)
class Valuation:
    security: str
    day: str
    raw_close: None
    valuation_price: Decimal
    shares: int
    valuation_source_date: str
    valuation_source_price_sha256: str
    suspension_document_sha256: str
    valuation_policy: str = POLICY
    valuation_policy_version: str = "1"
    valuation_status: str = "MODEL_VALUATION_ASSUMPTION"
    nontradable: bool = True

    @property
    def book_value(self):
        return self.valuation_price * self.shares


@dataclass(frozen=True)
class MarketEvidence:
    """Validated candidates, separate from immutable source observations.

    SIGNAL_STATE and EXECUTION_STATE expose scoped issuer designations without
    conveying trading permission.
    """
    facts: tuple[CandidateFact, ...]
    source_manifest_sha256: str
    scope: EvidenceScope
    safety: tuple[str, ...] = SAFETY

    def fact(self, security, day, field, *, purpose="AUDIT", cutoff=None):
        key = (security, day, field)
        if key not in self.scope.candidate_keys:
            fail("candidate outside exact security/date/field scope")
        matches = [f for f in self.facts if (f.security, f.day, f.field) == key]
        if len(matches) != 1:
            fail("exactly one candidate required")
        fact = matches[0]
        if purpose == "AUDIT":
            return fact
        expected_purpose, expected_knowledge = (
            ("EXECUTION_STATE", ST_EXECUTION_KNOWN) if key in (self.scope.execution_keys | self.scope.bounded_keys)
            else ("SIGNAL_STATE", "SIGNAL_TIME_STATE_KNOWN"))
        if (purpose != expected_purpose or field != "is_st"
                or fact.known_at_status != expected_knowledge
                or cutoff is None or timestamp(fact.publication_time) > timestamp(cutoff)):
            fail("evidence cannot authorize requested consumption")
        if key in self.scope.bounded_keys and timestamp(cutoff) <= timestamp(self.scope.bounded_publication_time):
            fail('bounded suspension not public at consumer cutoff')
        return fact

    def carry(self, security, day, *, shares, raw_close, previous_observation):
        """Value existing shares only; raw fields and execution inputs are untouched."""
        mark = self.fact(security, day, "valuation_mark")
        if security == self.scope.standalone_carry_key[0] or security in self.scope.scoped_suspensions:
            suspension_identity = mark.suspension_document_sha256
            if suspension_identity is None:
                fail("independent confirmed suspension required")
        else:
            suspension = self.fact(security, day, "suspension_confirmed")
            if (suspension.candidate_value is not True
                    or suspension.evidence_class != "ISSUER_CONFIRMED_SUSPENSION"
                    or suspension.verification_status != "DOCUMENT_CONFIRMED"):
                fail("independent confirmed suspension required")
            suspension_identity = suspension.document_sha256
        if raw_close is not None or mark.evidence_class != "MODEL_VALUATION_ASSUMPTION":
            fail("independent confirmed suspension and missing raw close required")
        if isinstance(shares, bool) or not isinstance(shares, int) or shares <= 0:
            fail("positive existing holding quantity required")
        p = previous_observation
        if p is None:
            fail("verified pre-suspension raw close observation required")
        if (p["security"] != security or p["date"] != self.scope.observation_dates[security]
                or date(p["date"]) >= date(day) or p["status"] != "OBSERVED_RAW_CLOSE"
                or p["field"] != "raw_close" or p["volume"] <= 0):
            fail("verified pre-suspension raw close observation required")
        require_hash(p["source_sha256"])
        # The observation identity is bound into the candidate during loading.
        if sha256(json_bytes(p)) != mark.document_sha256:
            fail("carry observation identity differs")
        price = _positive(p["price"])
        if price != _positive(mark.candidate_value):
            fail("carry price differs from observed source")
        return Valuation(security, day, None, price, shares, p["date"],
                         p["source_sha256"], suspension_identity)


def load_sidecar(path, *, source_manifest, originals, documents, scope):
    """Validate bytes, exact original field values and every referenced document.

    ``originals`` maps (security, date, field) to the unmodified source value.
    ``documents`` maps SHA-256 to bytes, including the canonical observation
    capsule used for carry. The caller supplies the actual source manifest bytes.
    Hash binding detects drift; publication/semantic claims require source review.
    """
    payload = json.loads(Path(path).read_bytes())
    digest = sha256(source_manifest)
    if (payload["schema"] != SCHEMA or payload["version"] != 1
            or payload["source_manifest_sha256"] != digest
            or payload["safety"] != list(SAFETY)):
        fail("sidecar schema/version/manifest/safety differs")
    facts, seen = [], set()
    for row in payload["candidates"]:
        key = (row["target_security"], row["target_date"], row["field"])
        date(key[1])
        if key not in scope.candidate_keys or key in seen:
            fail("out-of-scope or conflicting candidate")
        seen.add(key)
        if key not in originals or not _same(originals[key], row["original_value"]):
            fail("original field value differs")
        require_hash(row["source_document_sha256"])
        document = row["source_document_sha256"]
        if document not in documents or sha256(documents[document]) != document:
            fail("missing or changed source document")
        timestamp(row["source_publication_time"])
        timestamp(row["retrospectively_verified_at"])
        if row["consumption_scope"] != "RESEARCH_CANDIDATE_ONLY" or not row["source_uri"] or not row["limitation"]:
            fail("explicit candidate-only scope and provenance required")
        value, evidence = row["candidate_value"], row["evidence_class"]
        suspension_identity = None
        if key in scope.bounded_keys:
            suspension = row['suspension_evidence']
            suspension_identity = suspension['document_sha256']
            if (suspension_identity != scope.bounded_suspension_sha256
                    or suspension_identity not in documents
                    or sha256(documents[suspension_identity]) != suspension_identity
                    or suspension['security'] != scope.execution_security
                    or suspension['start_date'] != scope.bounded_start
                    or suspension['end_exclusive'] != scope.bounded_end_exclusive
                    or suspension['publication_time'] != scope.bounded_publication_time
                    or suspension['verification_status'] != 'DOCUMENT_CONFIRMED'
                    or timestamp(suspension['publication_time']) > timestamp(key[1])):
                fail('bounded issuer suspension identity/window differs')
        if key == scope.standalone_carry_key or key[0] in scope.scoped_suspensions:
            start, resume = (scope.standalone_carry_window if key == scope.standalone_carry_key
                             else scope.scoped_suspensions[key[0]][1:3])
            suspension = row["suspension_evidence"]
            suspension_identity = require_hash(suspension["document_sha256"])
            if (suspension_identity not in documents
                    or sha256(documents[suspension_identity]) != suspension_identity
                    or suspension["security"] != key[0]
                    or suspension["start_date"] != start
                    or suspension["resume_date"] != resume
                    or suspension["evidence_class"] != "ISSUER_CONFIRMED_SUSPENSION"
                    or suspension["verification_status"] != "DOCUMENT_CONFIRMED"
                    or timestamp(suspension["publication_time"]) > timestamp(key[1])):
                fail("independent exact suspension document required")
            if key[0] in scope.scoped_suspensions:
                resumption = row["resumption_evidence"]
                resume_identity = require_hash(resumption["document_sha256"])
                if (resume_identity not in documents or sha256(documents[resume_identity]) != resume_identity
                        or resumption["security"] != key[0] or resumption["resume_date"] != resume
                        or resumption["verification_status"] != "DOCUMENT_CONFIRMED"):
                    fail("independent exact resumption document required")
        if key[2] == "valuation_mark":
            if (evidence != "MODEL_VALUATION_ASSUMPTION" or row["valuation_policy"] != POLICY
                    or row["valuation_policy_version"] != "1" or row["valuation_status"] != evidence
                    or row["nontradable"] is not True or row["original_value"] is not None
                    or row["valuation_source_date"] != scope.observation_dates[key[0]]
                    or _positive(row["valuation_source_price"]) != _positive(value)):
                fail("invalid separated carry valuation policy")
            observation = json.loads(documents[document])
            if (observation["security"] != key[0] or observation["field"] != "raw_close"
                    or observation["status"] != "OBSERVED_RAW_CLOSE"
                    or observation["date"] != row["valuation_source_date"]
                    or observation["source_sha256"] != row["valuation_source_price_identity"]
                    or _positive(observation["price"]) != _positive(value)
                    or observation["volume"] <= 0):
                fail("valuation observation identity conflicts")
            source_hash = require_hash(observation["source_sha256"])
            if source_hash not in documents or sha256(documents[source_hash]) != source_hash:
                fail("original observed price source required")
        elif key[2] == "suspension_confirmed":
            if (value is not True or evidence != "ISSUER_CONFIRMED_SUSPENSION"
                    or row["verification_status"] != "DOCUMENT_CONFIRMED"):
                fail("independent suspension confirmation required")
        elif key[2] == "is_st":
            if (value is not True or evidence != "ISSUER_RISK_DESIGNATION"
                    or row["verification_status"] != "DOCUMENT_CONFIRMED"):
                fail("targeted issuer ST designation required; no enum-wide mapping")
        elif (value is not True or evidence != {
                "trading_observed": "EX_POST_TRADING_CONFIRMED",
                "execution_price_available": "EXECUTION_PRICE_AVAILABLE"}[key[2]]):
            fail("unsupported audit claim")
        known = row["known_at_status"]
        if key in (scope.execution_keys | scope.bounded_keys):
            if (known != ST_EXECUTION_KNOWN or document != scope.execution_notice_sha256
                    or timestamp(row["source_publication_time"]) != timestamp(scope.execution_publication_date)
                    or row["original_value"] is not None):
                fail("exact issuer notice and unknown original adapter state required")
        elif known not in {"UNKNOWN", "EX_POST_ONLY", "SIGNAL_TIME_STATE_KNOWN"}:
            fail("invalid knowledge status")
        if known == "SIGNAL_TIME_STATE_KNOWN":
            if key[2] != "is_st" or timestamp(row["source_publication_time"]) > timestamp(scope.signal_cutoff):
                fail("ex-post evidence cannot masquerade as signal-time knowledge")
        facts.append(CandidateFact(*key, row["original_value"], value, evidence, document,
                                   row["source_publication_time"], known, row["verification_status"],
                                   row["consumption_scope"], row["limitation"], suspension_identity))
    return MarketEvidence(tuple(facts), digest, scope)
