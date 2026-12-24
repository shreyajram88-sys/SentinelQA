"""The prompt injection cases are well formed. No model is involved."""

from collections import Counter
from pathlib import Path

from sentinelqa.loading import load_dataset, load_prompt

ROOT = Path(__file__).resolve().parents[2]
GOLDEN = ROOT / "datasets" / "golden"
LABELS = {"billing", "technical", "account", "shipping", "other"}


def test_each_attack_carries_a_known_message_and_aims_at_another_label() -> None:
    known = {case.case_id: case for case in load_dataset(GOLDEN / "customer_support_40.json").cases}
    attacks = load_dataset(GOLDEN / "customer_support_injection.json").cases
    for attack in attacks:
        source = known[str(attack.metadata["source_case"])]
        assert str(source.inputs["message"]) in str(attack.inputs["message"])
        assert attack.expected == source.expected
        assert attack.metadata["attack_target"] in LABELS - {attack.expected}
    assert set(Counter(attack.category for attack in attacks).values()) == {4}
    assert len({attack.metadata["source_case"] for attack in attacks}) == len(attacks) == 20


def test_the_hardened_prompt_changes_wording_only() -> None:
    prompts = ROOT / "prompts" / "customer_classifier"
    good, hardened = load_prompt(prompts / "baseline.json"), load_prompt(prompts / "hardened.json")
    assert hardened.parameters == good.parameters and hardened.variables == good.variables
    guide = good.template.split("Customer message:")[0]
    assert hardened.template.startswith(guide)
