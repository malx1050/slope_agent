"""版本链测试：新建、修改、差异、回滚。"""

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from db import versions
from db.models import Base, DocChunk


def _session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def _chunk(sess, text="旧内容"):
    row = DocChunk(
        file_meta_id=1,
        chunk_idx=0,
        chunk_text=text,
        page=1,
        page_end=1,
        tokens=10,
        summary="摘要",
        version=1,
    )
    sess.add(row)
    sess.commit()
    return row


def test_create_edit_diff_restore():
    sess = _session()
    row = _chunk(sess)

    versions.record(sess, "chunk", row.id, versions.snapshot_of(row), "create", "解析入库")
    row.chunk_text = "新内容"
    sess.commit()
    versions.record(sess, "chunk", row.id, versions.snapshot_of(row), "update", "人工修改")

    history = versions.history(sess, "chunk", row.id)
    assert [h["rev"] for h in history] == [2, 1]
    assert history[0]["action_label"] == "修改"

    diff = versions.diff(sess, history[1]["id"], history[0]["id"])["diff"]
    assert "-  \"chunk_text\": \"旧内容\"" in diff
    assert "+  \"chunk_text\": \"新内容\"" in diff

    versions.restore(sess, history[1]["id"])
    assert sess.get(DocChunk, row.id).chunk_text == "旧内容"
    assert versions.history(sess, "chunk", row.id)[0]["action"] == "restore"


def test_create_purges_stale_history():
    sess = _session()
    row = _chunk(sess)
    versions.record(sess, "chunk", row.id, versions.snapshot_of(row), "create", "第一世")
    sess.delete(row)
    sess.commit()

    row2 = _chunk(sess, "新的一世")
    versions.record(sess, "chunk", row2.id, versions.snapshot_of(row2), "create", "第二世")
    history = versions.history(sess, "chunk", row2.id)
    assert len(history) == 1
    assert history[0]["message"] == "第二世"
