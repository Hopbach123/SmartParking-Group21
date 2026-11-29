import threading
from types import SimpleNamespace
from app.v3.mqtt_runtime import BackendTransport

def test_runtime_error_log_does_not_expose_exception_text(caplog):
    try:
        raise RuntimeError("private_password_and_payload")
    except RuntimeError as error:
        BackendTransport._report_failure("ingestion",error)
    assert "type=RuntimeError" in caplog.text
    assert "private_password_and_payload" not in caplog.text

def test_dispatch_fault_is_logged_and_still_loses_authority(caplog):
    transport=object.__new__(BackendTransport)
    transport.connected=threading.Event();transport.connected.set()
    transport.errors=[];transport.dispatch_lock=threading.Lock()
    lost=[]
    def fail(command_id):
        raise RuntimeError("private_password_and_payload")
    transport.repo=SimpleNamespace(claim_outbox=fail)
    transport.database=SimpleNamespace(lose_ownership=lambda:lost.append(True))
    assert transport.dispatch("test") is False
    assert lost==[True]
    assert "stage=dispatch" in caplog.text
    assert "private_password_and_payload" not in caplog.text
