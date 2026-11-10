import json

import pytest
from fastapi.testclient import TestClient

from loldraft.api import create_app
from loldraft.config import Config, now_ts
from loldraft.model import Predictor
from loldraft.portable import export_portable_model
from loldraft.schemas import Draft, Pick


def test_player_serves_local_inference_and_has_no_admin_routes(tmp_path, trained):
    admin = Predictor(trained[0])
    admin.reload()
    model = tmp_path / "prediction-model.json"
    export_portable_model(admin.artifact, model)
    data_dir = tmp_path / "player-cache"
    config = Config(data_dir=data_dir, prediction_model=model, riot_key="SYNTHETIC_SHOULD_NOT_LOAD",
                    lcu_enabled=True, riot_live_approved=True)
    with TestClient(create_app(config)) as client:
        state = client.get("/api/state").json()
        assert state["inference_only"] and state["prediction"]["ready"]
        assert state["dataset"] is None and state["configuration"]["database"] is None
        assert not state["api_key_configured"] and not state["integration"]["live_enabled"]
        for method, path in (("POST", "train"), ("POST", "collect"), ("POST", "import"),
                             ("POST", "setup/key"), ("PUT", "settings"), ("POST", "jobs/stop"),
                             ("POST", "replay/0")):
            assert client.request(method, "/api/" + path, json={}).status_code == 404
        assert client.post("/api/mode", json={"mode": "live"}).status_code == 409
        draft = Draft(side="unknown")
        draft.allies[0] = Pick(champion_id=1, state="hover")
        draft.enemies[0] = Pick(champion_id=2, state="locked")
        actual = client.post("/api/draft", json=draft.model_dump()).json()
        for key, hovers in (("prediction", True), ("confirmed", False)):
            expected = admin.predict(draft, include_hovers=hovers)
            assert actual[key]["ready"] and actual[key]["tentative"] == expected["tentative"]
            assert actual[key]["probability"] == pytest.approx(expected["probability"], abs=1e-12)
        assert not data_dir.exists()


def test_player_fails_closed_for_corrupt_and_expired_models(tmp_path, trained, monkeypatch):
    admin = Predictor(trained[0])
    admin.reload()
    model = tmp_path / "prediction-model.json"
    export_portable_model(admin.artifact, model)
    player = Predictor(tmp_path, portable_path=model)
    assert player.predict(Draft())["ready"]
    monkeypatch.setattr("loldraft.model.now_ts", lambda: max(now_ts(), admin.artifact["metadata"]["expires_at"] + 1))
    assert "expired" in player.predict(Draft())["reason"]
    invalid = json.loads(model.read_text(encoding="utf-8"))
    invalid["coefficients"] = [0]
    model.write_text(json.dumps(invalid), encoding="utf-8")
    assert "invalid" in player.predict(Draft())["reason"]
