"""Evidence-preserving structured interpretation, separate from semantic confirmation."""
from dataclasses import dataclass
from .expressions import parse_expression
from .verification import LogicContext, Proof


@dataclass(frozen=True)
class Interpretation:
    contract_id: str
    rule_version: str
    rule_text: str
    expression: object | None
    evidence: tuple
    semantic_status: str
    exception_policy: str | None
    reason: str | None = None
    confirmation_basis: str | None = None


def interpret(contract_id, rule, template):
    """Consume PM-01 rule mappings and an explicitly supplied deterministic template.

    Evidence offsets are exact spans into the original rule text. They preserve
    traceability, not proof of natural-language meaning; confirmation is external.
    """
    text = rule['text']
    if not text.strip() or not rule['version']:
        raise ValueError('original settlement rules and version required')
    if template is None:
        return Interpretation(contract_id, rule['version'], text, None, (), 'UNCONFIRMED', None,
                              'NO_SUPPORTED_TEMPLATE')
    expression = parse_expression(template['expression'])
    evidence = tuple(template['evidence'])
    if not evidence:
        raise ValueError('interpretation requires original-rule evidence')
    for span in evidence:
        start, end = span['start'], span['end']
        if not 0 <= start < end <= len(text) or text[start:end] != span['quote']:
            raise ValueError('evidence must match exact original rule spans')
    status = template['semantic_status']
    if status not in ('UNCONFIRMED', 'CONFIRMED', 'CONFLICT'):
        raise ValueError('unknown semantic status')
    if status == 'CONFIRMED' and not template.get('confirmation_basis'):
        raise ValueError('semantic confirmation requires separately recorded basis')
    return Interpretation(contract_id, rule['version'], text, expression, evidence, status,
                          template.get('exception_policy'), confirmation_basis=template.get('confirmation_basis'))


def verify_interpretations(interpretations, relation, *, premises=(), cumulative_monotonicity=False):
    """Return a mathematical proof without promoting unconfirmed settlement semantics."""
    refs = tuple(dict(contract_id=x.contract_id, version=x.rule_version, text=x.rule_text,
                      evidence=x.evidence, confirmation_basis=x.confirmation_basis,
                      exception_policy=x.exception_policy) for x in interpretations)
    if any(x.expression is None for x in interpretations):
        return Proof(relation, 'UNKNOWN', '', (), refs, reason='UNSUPPORTED_SETTLEMENT_SEMANTICS')
    context = LogicContext([x.expression for x in interpretations], premises,
                           cumulative_monotonicity=cumulative_monotonicity)
    policies = {x.exception_policy for x in interpretations}
    compatible = len(policies) == 1 and None not in policies
    semantic = 'CONFIRMED' if compatible and all(x.semantic_status == 'CONFIRMED' for x in interpretations) else 'UNCONFIRMED'
    if any(x.semantic_status == 'CONFLICT' for x in interpretations):
        semantic = 'CONFLICT'
    proof = context.prove(relation, rule_refs=refs, semantic_status=semantic)
    return proof
