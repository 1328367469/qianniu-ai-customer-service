from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).parents[1]))

from src.uia_adapter import INPUT_ID, SEND_ID


def test_contract_ids():
    assert INPUT_ID.endswith("plainTextEdit")
    assert SEND_ID.endswith("sendMsg")
