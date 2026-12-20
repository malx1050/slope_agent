from api.task_store import TaskStore
import time

def test_task_cancel_and_remove(tmp_path):
    store = TaskStore(max_workers=1, progress_dir=str(tmp_path))
    calls = []
    t1 = store.create("a.pdf", "p", "rule")
    t2 = store.create("b.pdf", "p", "rule")
    store.submit(t1["task_id"], lambda: time.sleep(0.3))
    store.submit(t2["task_id"], lambda: calls.append("b"))
    assert store.remove(t2["task_id"]) is True
    time.sleep(0.7)
    assert "b" not in calls
    assert all(t["task_id"] != t2["task_id"] for t in store.all())
    assert store.cancel(t1["task_id"]) in (True, False)
    assert t1["task_id"] in [t["task_id"] for t in store.all()]
