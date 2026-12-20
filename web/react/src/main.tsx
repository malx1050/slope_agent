import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import "./styles.css";

type Tab = "chat" | "rule" | "case" | "settings";

type Session = { session_id: string; title: string; last_active_at?: string; count?: number };
type Msg = { role: string; content: string; created_at?: string };
type Ev = { seq: number; type: string; data: any };

const api = async (path: string, opts: RequestInit = {}): Promise<any> => {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
    ...opts,
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail || `请求失败 ${res.status}`);
  }
  return res.json();
};

const answerOf = (content: string): any => {
  try {
    const payload = JSON.parse(content);
    return payload.answer || null;
  } catch {
    return null;
  }
};

/* ---------------- 对话 ---------------- */

function ChatView() {
  const [sessions, setSessions] = useState<Session[]>([]);
  const [sessionId, setSessionId] = useState<string>("");
  const [messages, setMessages] = useState<Msg[]>([]);
  const [streamText, setStreamText] = useState("");
  const [toolNote, setToolNote] = useState("");
  const [running, setRunning] = useState(false);
  const [question, setQuestion] = useState("");
  const [evidence, setEvidence] = useState<any[]>([]);
  const esRef = useRef<EventSource | null>(null);
  const bottomRef = useRef<HTMLDivElement | null>(null);

  const loadSessions = useCallback(async () => {
    const data = await api("/api/sessions");
    setSessions(data.sessions || []);
    return data.sessions || [];
  }, []);

  const loadMessages = useCallback(async (sid: string) => {
    if (!sid) return;
    const data = await api(`/api/sessions/${sid}/messages`);
    setMessages(data.messages || []);
  }, []);

  useEffect(() => {
    loadSessions().then((list) => {
      if (list.length) setSessionId(list[0].session_id);
    });
  }, [loadSessions]);

  useEffect(() => {
    if (sessionId) loadMessages(sessionId);
  }, [sessionId, loadMessages]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, streamText]);

  const follow = useCallback(
    (runId: string) => {
      esRef.current?.close();
      setRunning(true);
      setStreamText("");
      const es = new EventSource(`/api/runs/${runId}/events?after=0`);
      esRef.current = es;
      const finish = async () => {
        localStorage.removeItem("activeRun");
        es.close();
        esRef.current = null;
        setRunning(false);
        setToolNote("");
        if (sessionId) await loadMessages(sessionId);
        await loadSessions();
      };
      es.addEventListener("token", (ev) => {
        const data = JSON.parse((ev as MessageEvent).data || "{}");
        setStreamText((prev) => prev + (data.text || ""));
      });
      es.addEventListener("tool", (ev) => {
        const data = JSON.parse((ev as MessageEvent).data || "{}");
        if (data.status === "running") setToolNote(`正在调用 ${data.name}`);
        if (data.status === "done") setToolNote(`${data.name}：${data.summary || "完成"}`);
      });
      es.addEventListener("answer", (ev) => {
        const data = JSON.parse((ev as MessageEvent).data || "{}");
        setEvidence(data.answer?.evidence || []);
        finish();
      });
      es.addEventListener("error-", () => finish());
      es.addEventListener("error", () => finish());
    },
    [sessionId, loadMessages, loadSessions],
  );

  // 切页回来：接上没跑完的运行
  useEffect(() => {
    const raw = localStorage.getItem("activeRun");
    if (!raw) return;
    try {
      const saved = JSON.parse(raw);
      api(`/api/runs/${saved.run_id}`).then((info) => {
        if (info.status === "running") {
          setSessionId(saved.session_id);
          follow(saved.run_id);
        } else {
          localStorage.removeItem("activeRun");
        }
      });
    } catch {
      localStorage.removeItem("activeRun");
    }
  }, [follow]);

  const send = async () => {
    const text = question.trim();
    if (!text || running) return;
    let sid = sessionId;
    if (!sid) {
      const created = await api("/api/session", { method: "POST", body: "{}" });
      sid = created.session_id;
      setSessionId(sid);
      await loadSessions();
    }
    setQuestion("");
    setMessages((prev) => [...prev, { role: "user", content: text }]);
    setEvidence([]);
    const run = await api("/api/runs", {
      method: "POST",
      body: JSON.stringify({ session_id: sid, question: text }),
    });
    localStorage.setItem("activeRun", JSON.stringify({ run_id: run.run_id, session_id: sid }));
    follow(run.run_id);
  };

  const stop = () => {
    esRef.current?.close();
    esRef.current = null;
    setRunning(false);
  };

  return (
    <div className="chat-layout">
      <aside className="panel sessions">
        <div className="panel-head">
          <span>会话</span>
          <button
            className="btn primary small"
            onClick={async () => {
              const created = await api("/api/session", { method: "POST", body: "{}" });
              await loadSessions();
              setSessionId(created.session_id);
            }}
          >
            新对话
          </button>
        </div>
        <div className="session-list">
          {sessions.map((s) => (
            <button
              key={s.session_id}
              className={`session-item ${s.session_id === sessionId ? "active" : ""}`}
              onClick={() => setSessionId(s.session_id)}
            >
              <b>{s.title || "新对话"}</b>
              <span>{s.count ? `${s.count} 条` : ""}</span>
            </button>
          ))}
          {!sessions.length && <p className="empty">还没有会话</p>}
        </div>
      </aside>

      <section className="panel conversation">
        <div className="panel-head">
          <span>对话</span>
          {running && (
            <button className="btn ghost small" onClick={stop}>
              停止
            </button>
          )}
        </div>
        <div className="messages">
          {messages.map((m, i) => (
            <MessageRow key={i} msg={m} />
          ))}
          {running && (
            <div className="msg assistant live">
              <div className="bubble">
                {streamText || "正在分析…"}
                {toolNote && <div className="tool-note">{toolNote}</div>}
              </div>
            </div>
          )}
          <div ref={bottomRef} />
        </div>
        <div className="composer">
          <textarea
            value={question}
            placeholder="问点什么，比如：G209 沿线有哪些危岩体？"
            onChange={(e) => setQuestion(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                send();
              }
            }}
          />
          <button className="btn primary" disabled={running || !question.trim()} onClick={send}>
            {running ? "生成中" : "发送"}
          </button>
        </div>
      </section>

      <aside className="panel evidence">
        <div className="panel-head">
          <span>参考依据</span>
          <em>{evidence.length}</em>
        </div>
        <div className="evidence-list">
          {evidence.map((e, i) => (
            <div className="evidence-card" key={i}>
              <div className="evidence-src">
                [{i + 1}] {e.spec || e.file || "资料"}
                {e.page ? ` · 第 ${e.page} 页` : ""}
              </div>
              <p>{(e.text || "").slice(0, 180)}</p>
            </div>
          ))}
          {!evidence.length && <p className="empty">回答后这里会列出引用片段</p>}
        </div>
      </aside>
    </div>
  );
}

function MessageRow({ msg }: { msg: Msg }) {
  if (msg.role === "user") {
    return (
      <div className="msg user">
        <div className="bubble">{msg.content}</div>
      </div>
    );
  }
  const answer = answerOf(msg.content);
  if (!answer) {
    return (
      <div className="msg assistant">
        <div className="bubble">{msg.content}</div>
      </div>
    );
  }
  return (
    <div className="msg assistant">
      <div className="bubble">
        {answer.conclusion}
        {answer.notes && <div className="notes">{answer.notes}</div>}
        {(answer.evidence || []).length > 0 && (
          <div className="cites">
            {answer.evidence.slice(0, 4).map((e: any, i: number) => (
              <span key={i} className="cite">
                [{i + 1}] {e.spec || "资料"} {e.page ? `P${e.page}` : ""}
              </span>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

/* ---------------- 知识库 ---------------- */

function KnowledgeView({ library }: { library: "rule" | "doc" }) {
  const [tree, setTree] = useState<any>(null);
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const [modal, setModal] = useState<any>(null);
  const [versions, setVersions] = useState<any[]>([]);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    const data = await api(`/api/knowledge/tree?library=${library}`);
    setTree(data);
  }, [library]);

  useEffect(() => {
    load();
  }, [load]);

  const act = async (fn: () => Promise<any>) => {
    setBusy(true);
    try {
      await fn();
      await load();
    } catch (e: any) {
      alert(e.message);
    } finally {
      setBusy(false);
    }
  };

  const addNode = (fileId: number, parentId: number | null, level: number) => {
    const title = prompt(level === 1 ? "新章标题" : level === 2 ? "新节标题" : "新条标题");
    if (!title) return;
    act(() =>
      api(`/api/knowledge/files/${fileId}/nodes`, {
        method: "POST",
        body: JSON.stringify({ parent_id: parentId, title }),
      }),
    );
  };

  const rename = (node: any) => {
    const title = prompt("新标题", node.label);
    if (!title) return;
    act(() => api(`/api/knowledge/nodes/${node.nid}`, { method: "PATCH", body: JSON.stringify({ title }) }));
  };

  const remove = (node: any) => {
    if (!confirm(`删除「${node.label}」及其内容？`)) return;
    act(() => api(`/api/knowledge/nodes/${node.nid}?mode=cascade`, { method: "DELETE" }));
  };

  const addChunk = (node: any) => {
    const text = prompt("片段正文");
    if (!text) return;
    act(() =>
      api(`/api/knowledge/nodes/${node.nid}/chunks`, {
        method: "POST",
        body: JSON.stringify({ text }),
      }),
    );
  };

  const renderNode = (node: any, depth: number, fileId = 0) => {
    const key = `${node.kind}:${node.nid || node.chunk_id || node.label}`;
    const nodeFileId = node.file_id || fileId;
    const isOpen = open[key] ?? false;
    const hasKids = (node.children || []).length > 0;
    const level = node.kind === "chapter" ? 1 : node.kind === "section" ? 2 : node.kind === "clause" ? 3 : 0;
    return (
      <div className={`tnode ${node.kind}`} key={key} style={{ paddingLeft: depth * 16 }}>
        <div className="trow">
          <button
            className="twist"
            onClick={() => setOpen({ ...open, [key]: !isOpen })}
            disabled={!hasKids}
          >
            {hasKids ? (isOpen ? "▾" : "▸") : "·"}
          </button>
          <span className="tlabel">{node.label}</span>
          <span className="tsum">{node.summary || ""}</span>
          <span className="tmeta">{node.kind === "chunk" ? `${node.tokens || 0} tk` : `${node.chunks || 0} 段`}</span>
          <span className="tactions">
            {node.kind !== "chunk" && level < 3 && (
              <button onClick={() => addNode(nodeFileId, node.nid, level + 1)} title="新建子级">
                ＋
              </button>
            )}
            {node.kind !== "chunk" && node.kind !== "file" && (
              <>
                <button onClick={() => rename(node)} title="重命名">
                  ✎
                </button>
                <button onClick={() => remove(node)} title="删除">
                  ✕
                </button>
                <button onClick={() => addChunk(node)} title="新增片段">
                  ¶
                </button>
              </>
            )}
            {node.kind === "chunk" && (
              <button
                title="查看片段"
                onClick={async () => {
                  const data = await api(`/api/knowledge/chunks/${node.chunk_id}`);
                  const hist = await api(
                    `/api/versions?entity_type=chunk&entity_id=${node.chunk_id}`,
                  ).catch(() => ({ versions: [] }));
                  setVersions(hist.versions || []);
                  setModal(data);
                }}
              >
                查看
              </button>
            )}
            {node.kind === "chunk" && (
              <button
                title="删除片段"
                onClick={async () => {
                  if (!confirm("删除这个片段？")) return;
                  await api(`/api/knowledge/chunks/${node.chunk_id}`, { method: "DELETE" });
                  load();
                }}
              >
                ✕
              </button>
            )}
            {node.kind === "file" && node.file_id && (
              <button title="打开 PDF" onClick={() => window.open(`/api/knowledge/files/${node.file_id}/pdf`, "_blank")}>
                PDF
              </button>
            )}
          </span>
        </div>
        {isOpen && hasKids && <div className="tchildren">{node.children.map((c: any) => renderNode(c, depth + 1, nodeFileId))}</div>}
      </div>
    );
  };

  return (
    <section className="panel knowledge">
      <div className="panel-head">
        <span>{library === "rule" ? "规则库" : "案例库"}</span>
        <em>{tree?.summary || ""}</em>
        <button className="btn ghost small" onClick={load} disabled={busy}>
          刷新
        </button>
      </div>
      <div className="tree">
        {(tree?.children || []).map((n: any) => renderNode(n, 0))}
        {tree && !tree.children?.length && <p className="empty">这个库还是空的</p>}
      </div>
      {modal && (
        <div className="modal-mask" onClick={() => setModal(null)}>
          <div className="modal" onClick={(e) => e.stopPropagation()}>
            <div className="modal-head">
              <b>片段</b>
              <button onClick={() => setModal(null)}>关闭</button>
            </div>
            <pre>{modal.text}</pre>
            <div className="modal-foot">
              {modal.page ? `第 ${modal.page} 页 · ` : ""}
              {modal.tokens || 0} tokens
            </div>
            {versions.length > 0 && (
              <div className="history">
                <h4>版本历史</h4>
                {versions.map((v) => (
                  <div className="history-row" key={v.id}>
                    <span>v{v.rev}</span>
                    <span>{v.action_label || v.action}</span>
                    <span>{v.message || ""}</span>
                    {v.rev > 1 && (
                      <button
                        className="btn ghost small"
                        onClick={async () => {
                          await api(`/api/versions/${v.id}/restore`, { method: "POST" });
                          const data = await api(`/api/knowledge/chunks/${modal.chunk_id}`);
                          setModal(data);
                          load();
                        }}
                      >
                        回滚
                      </button>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}
    </section>
  );
}

/* ---------------- 设置 ---------------- */

function SettingsView() {
  const [health, setHealth] = useState<any>(null);
  const [skills, setSkills] = useState<any[]>([]);
  const [workers, setWorkers] = useState(2);
  const [skill, setSkill] = useState<any>(null);
  const [runOut, setRunOut] = useState("");
  const [skillArgs, setSkillArgs] = useState("");

  const load = async () => {
    const h = await api("/api/health");
    setHealth(h);
    const s = await api("/api/skills");
    setSkills(s.skills || []);
    const w = await api("/api/settings/workers");
    setWorkers(w.workers);
  };

  useEffect(() => {
    load();
  }, []);

  return (
    <section className="panel settings">
      <div className="panel-head">
        <span>设置</span>
      </div>
      <div className="settings-grid">
        <div className="card">
          <h3>关于</h3>
          <p>版本 v{health?.version || "—"}</p>
          <p>技能 {skills.length} 个 · 工具 {health?.tools || 0} 个</p>
          <p>数据库 {health?.db_readable ? "可读" : "异常"} · 向量 {health?.vec_loaded ? "已加载" : "未加载"}</p>
        </div>
        <div className="card">
          <h3>上传并发</h3>
          <div className="row">
            <input
              type="number"
              min={1}
              max={6}
              value={workers}
              onChange={(e) => setWorkers(Number(e.target.value))}
            />
            <button
              className="btn primary small"
              onClick={async () => {
                const out = await api("/api/settings/workers", {
                  method: "PUT",
                  body: JSON.stringify({ workers }),
                });
                setWorkers(out.workers);
              }}
            >
              保存
            </button>
          </div>
          <p className="hint">超出并发的上传会显示「排队中（第 N 位）」。</p>
        </div>
        <div className="card">
          <h3>模型</h3>
          {Object.entries(health?.models || {}).map(([k, ok]) => (
            <p key={k}>
              {k}：{ok ? "在线" : "离线"}
            </p>
          ))}
        </div>
      </div>

      <div className="panel-head sub">
        <span>技能</span>
      </div>
      <div className="skills">
        {skills.map((s) => (
          <div className="skill-card" key={s.name}>
            <div className="skill-head">
              <b>{s.name}</b>
              <span>{s.desc}</span>
              <button
                className="btn ghost small"
                onClick={async () => {
                  const info = await api(`/api/skills/${s.name}`);
                  setSkill(info);
                  setSkillArgs("");
                  setRunOut("");
                }}
              >
                查看
              </button>
            </div>
          </div>
        ))}
      </div>

      {skill && (
        <div className="modal-mask" onClick={() => setSkill(null)}>
          <div className="modal wide" onClick={(e) => e.stopPropagation()}>
            <div className="modal-head">
              <b>{skill.name}</b>
              <button onClick={() => setSkill(null)}>关闭</button>
            </div>
            <p className="hint">{skill.desc}</p>
            <pre className="skill-body">{skill.body}</pre>
            <div className="run-form">
              <input
                placeholder="步骤参数，如 ingest 当前项目 /path/file.pdf rule 名称"
                value={skillArgs}
                onChange={(e) => setSkillArgs(e.target.value)}
              />
              <button
                className="btn primary small"
                onClick={async () => {
                  setRunOut("运行中…");
                  try {
                    const res = await api(`/api/skills/${skill.name}/run`, {
                      method: "POST",
                      body: JSON.stringify({
                        args: skillArgs.split(/\s+/).filter(Boolean),
                      }),
                    });
                    setRunOut(JSON.stringify(res, null, 2));
                  } catch (e: any) {
                    setRunOut(e.message);
                  }
                }}
              >
                运行
              </button>
            </div>
            {runOut && <pre className="run-out">{runOut}</pre>}
          </div>
        </div>
      )}
    </section>
  );
}

/* ---------------- 外壳 ---------------- */

function ImportButton({ onDone }: { onDone: (msg: string) => void }) {
  const ref = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);

  const pick = () => ref.current?.click();
  const change = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(e.target.files || []);
    if (!files.length) return;
    setBusy(true);
    for (const file of files) {
      const form = new FormData();
      form.append("file", file);
      try {
        const res = await fetch("/api/chat/upload", { method: "POST", body: form }).then((r) => r.json());
        onDone(`${file.name} 已入队（${res.library === "rule" ? "规则库" : "案例库"}）`);
      } catch {
        onDone(`${file.name} 上传失败`);
      }
    }
    setBusy(false);
    e.target.value = "";
  };

  return (
    <>
      <input ref={ref} type="file" accept=".pdf" multiple hidden onChange={change} />
      <button className="btn primary small" disabled={busy} onClick={pick}>
        {busy ? "上传中…" : "导入资料"}
      </button>
    </>
  );
}

function App() {
  const [tab, setTab] = useState<Tab>((location.hash.replace("#", "") as Tab) || "chat");
  const [toast, setToast] = useState("");
  const go = (next: Tab) => {
    setTab(next);
    history.replaceState(null, "", `#${next}`);
  };
  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <span className="dot" />
          边坡风险助手
        </div>
        <nav>
          {(
            [
              ["chat", "对话"],
              ["rule", "规则库"],
              ["case", "案例库"],
              ["settings", "设置"],
            ] as [Tab, string][]
          ).map(([key, label]) => (
            <button key={key} className={tab === key ? "active" : ""} onClick={() => go(key)}>
              {label}
            </button>
          ))}
        </nav>
        <div className="top-right">
          <ImportButton onDone={(msg) => setToast(msg)} />
        </div>
      </header>
      {toast && (
        <div className="toast" onClick={() => setToast("")}>
          {toast}
        </div>
      )}
      <main>
        {tab === "chat" && <ChatView />}
        {tab === "rule" && <KnowledgeView library="rule" />}
        {tab === "case" && <KnowledgeView library="doc" />}
        {tab === "settings" && <SettingsView />}
      </main>
    </div>
  );
}

createRoot(document.getElementById("root")!).render(<App />);
