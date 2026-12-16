import { FormEvent, useCallback, useEffect, useRef, useState } from "react";
import { api, auth, ChatResponse, Order, StockRow, User } from "./api";

export default function App() {
  const [user, setUser] = useState<User | null>(null);
  const [checking, setChecking] = useState(!!auth.token);

  useEffect(() => {
    if (!auth.token) return;
    api.me().then(setUser).catch(() => auth.clear()).finally(() => setChecking(false));
  }, []);

  if (checking) return null;
  if (!user) return <Login onLogin={setUser} />;
  return <Shell user={user} onLogout={() => { auth.clear(); setUser(null); }} />;
}

// ---------------------------------------------------------------- login

function Login({ onLogin }: { onLogin: (u: User) => void }) {
  const [mode, setMode] = useState<"login" | "register">("login");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [name, setName] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true); setError("");
    try {
      const res = mode === "login" ? await api.login(username, password) : await api.register(username, password, name);
      auth.set(res.access_token);
      onLogin(res.user);
    } catch (err) { setError((err as Error).message); } finally { setBusy(false); }
  }

  return (
    <div className="login">
      <form onSubmit={submit} className="card">
        <h1>🌶️ Spice Route</h1>
        <p className="muted">AI ordering assistant</p>
        <input placeholder="Username" value={username} onChange={e => setUsername(e.target.value)} autoFocus required />
        {mode === "register" && <input placeholder="Your name" value={name} onChange={e => setName(e.target.value)} required />}
        <input placeholder="Password" type="password" value={password} onChange={e => setPassword(e.target.value)} required />
        {error && <div className="error">{error}</div>}
        <button disabled={busy}>{mode === "login" ? "Sign in" : "Create account"}</button>
        <button type="button" className="link" onClick={() => setMode(mode === "login" ? "register" : "login")}>
          {mode === "login" ? "New customer? Create an account" : "Have an account? Sign in"}
        </button>
        <p className="hint">Demo: <b>customer</b> / <b>chef</b> / <b>frontdesk</b>, password <b>Demo@12345</b></p>
      </form>
    </div>
  );
}

// ---------------------------------------------------------------- layout

function Shell({ user, onLogout }: { user: User; onLogout: () => void }) {
  const [orders, setOrders] = useState<Order[]>([]);
  const refresh = useCallback(() => { api.orders().then(setOrders).catch(() => {}); }, []);

  useEffect(() => { refresh(); const t = setInterval(refresh, 5000); return () => clearInterval(t); }, [refresh]);

  return (
    <div className="app">
      <header>
        <b>🌶️ Spice Route</b>
        <span className="muted">{user.display_name} · <span className={`role ${user.role}`}>{user.role}</span></span>
        <button className="link" onClick={onLogout}>Sign out</button>
      </header>
      <main>
        <Chat user={user} onTurn={refresh} />
        <aside>
          <OrdersPanel user={user} orders={orders} refresh={refresh} />
          {user.role !== "customer" && <StockPanel canRestock={user.role === "chef"} />}
        </aside>
      </main>
    </div>
  );
}

// ---------------------------------------------------------------- chat

type Msg = { from: "user" | "bot"; text: string; meta?: ChatResponse };

const GREETING: Record<string, string> = {
  customer: "Hi! I can recommend dishes, take your order, change it, and keep you posted. What are you in the mood for?",
  chef: "Hi chef! Ask me for the queue, start an order, or tell me what you couldn't make (e.g. \"order 3: out of salmon, rest done\").",
  frontdesk: "Hi! I can list active orders, update or cancel orders, and check stock.",
};

function Chat({ user, onTurn }: { user: User; onTurn: () => void }) {
  const [msgs, setMsgs] = useState<Msg[]>([{ from: "bot", text: GREETING[user.role] }]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const sessionId = useRef<string | null>(null);
  const end = useRef<HTMLDivElement>(null);

  useEffect(() => { end.current?.scrollIntoView({ behavior: "smooth" }); }, [msgs, busy]);

  async function send(e: FormEvent) {
    e.preventDefault();
    const text = input.trim();
    if (!text || busy) return;
    setInput("");
    setMsgs(m => [...m, { from: "user", text }]);
    setBusy(true);
    try {
      const res = await api.chat(text, sessionId.current);
      sessionId.current = res.session_id;
      setMsgs(m => [...m, { from: "bot", text: res.reply, meta: res }]);
      onTurn();
    } catch (err) {
      setMsgs(m => [...m, { from: "bot", text: `⚠️ ${(err as Error).message}` }]);
    } finally { setBusy(false); }
  }

  return (
    <section className="chat">
      <div className="messages">
        {msgs.map((m, i) => (
          <div key={i} className={`msg ${m.from}`}>
            <div className="bubble">{m.text}</div>
            {m.meta && <Trace meta={m.meta} />}
          </div>
        ))}
        {busy && <div className="msg bot"><div className="bubble typing">thinking…</div></div>}
        <div ref={end} />
      </div>
      <form className="composer" onSubmit={send}>
        <input value={input} onChange={e => setInput(e.target.value)} placeholder="Type a message…" maxLength={2000} />
        <button disabled={busy || !input.trim()}>Send</button>
      </form>
    </section>
  );
}

function Trace({ meta }: { meta: ChatResponse }) {
  if (meta.blocked) return <div className="trace blocked">🛡️ blocked by guardrail: {meta.guardrail.join(", ")}</div>;
  if (!meta.trace.length) return null;
  return <div className="trace">{meta.trace.map((t, i) => <span key={i} className={t.call.endsWith("_agent") ? "agent" : ""}>{t.call}</span>)}</div>;
}

// ---------------------------------------------------------------- orders

function OrdersPanel({ user, orders, refresh }: { user: User; orders: Order[]; refresh: () => void }) {
  const title = user.role === "chef" ? "Kitchen queue" : user.role === "frontdesk" ? "All orders" : "My orders";
  const visible = user.role === "frontdesk" ? orders.filter(o => o.status !== "draft") : orders;
  return (
    <div className="panel">
      <h3>{title}</h3>
      {!visible.length && <p className="muted">No orders yet.</p>}
      {visible.map(o => <OrderCard key={o.order_id} order={o} user={user} refresh={refresh} />)}
    </div>
  );
}

function OrderCard({ order, user, refresh }: { order: Order; user: User; refresh: () => void }) {
  const [picked, setPicked] = useState<number[]>([]);
  const [error, setError] = useState("");
  const [audit, setAudit] = useState("");
  const act = (p: Promise<unknown>) => p.then(() => { setPicked([]); setError(""); refresh(); }).catch(e => setError(e.message));
  const pending = order.lines.filter(l => l.status === "pending");
  const isChef = user.role === "chef";

  return (
    <div className="order">
      <div className="order-head">
        <b>#{order.order_id}</b>
        {user.role !== "customer" && <span className="muted">{order.customer}</span>}
        <span className={`status ${order.status}`}>{order.status.replace("_", " ")}</span>
      </div>
      <ul>
        {order.lines.map(l => (
          <li key={l.line_id} className={`line ${l.status}`}>
            {isChef && order.status === "preparing" && l.status === "pending" && (
              <input type="checkbox" title="mark unavailable" checked={picked.includes(l.line_id)}
                onChange={e => setPicked(p => e.target.checked ? [...p, l.line_id] : p.filter(x => x !== l.line_id))} />
            )}
            {l.quantity} × {l.item} <span className="muted">{l.unit_price}</span>
            {l.status !== "pending" && <em> · {l.status}{l.reason ? ` (${l.reason})` : ""}</em>}
          </li>
        ))}
      </ul>
      <div className="order-foot">
        <span>Total {order.total}{order.refund_due && <span className="refund"> · refund {order.refund_due}</span>}</span>
        <span className="actions">
          {isChef && order.status === "placed" && <button onClick={() => act(api.start(order.order_id))}>Start</button>}
          {isChef && order.status === "preparing" && pending.length > 0 && (
            picked.length
              ? <button className="warn" onClick={() => act(api.fulfil(order.order_id, picked, prompt("Reason?", "ran out") || "unavailable"))}>Partial ({picked.length} unavailable)</button>
              : <button onClick={() => act(api.fulfil(order.order_id, [], ""))}>All done</button>
          )}
          {user.role === "frontdesk" && order.status !== "draft" && <button className="small" title="Judge LLM checks the order against the customer's chat"
            onClick={() => { setAudit("auditing…"); api.audit(order.order_id).then(r => setAudit(`${r.passed ? "✅ pass" : "❌ fail"} · score ${r.mean} · ${r.fact_check.match ? "items match" : r.fact_check.mismatches.join("; ")} · ${r.summary}`)).catch(e => setAudit(e.message)); }}>Audit</button>}
          {user.role === "frontdesk" && order.status === "ready" && <button onClick={() => act(api.complete(order.order_id))}>Hand over</button>}
          {user.role === "frontdesk" && ["placed", "preparing", "partially_fulfilled"].includes(order.status) &&
            <button className="warn" onClick={() => confirm(`Cancel order #${order.order_id}?`) && act(api.cancel(order.order_id, "cancelled by front desk"))}>Cancel</button>}
        </span>
      </div>
      {isChef && order.status === "preparing" && pending.length > 0 && <div className="hint">Tick items you can't make, then “Partial”.</div>}
      {error && <div className="error">{error}</div>}
      {audit && <div className="hint">{audit}</div>}
    </div>
  );
}

// ---------------------------------------------------------------- stock

function StockPanel({ canRestock }: { canRestock: boolean }) {
  const [rows, setRows] = useState<StockRow[]>([]);
  const load = useCallback(() => { api.inventory().then(setRows).catch(() => {}); }, []);
  useEffect(() => { load(); const t = setInterval(load, 5000); return () => clearInterval(t); }, [load]);
  return (
    <div className="panel">
      <h3>Stock</h3>
      <table>
        <tbody>
          {rows.map(r => (
            <tr key={r.item_id} className={r.stock === 0 ? "out" : r.stock <= 5 ? "low" : ""}>
              <td>{r.name}</td><td className="num">{r.stock}</td>
              {canRestock && <td><button className="small" onClick={() => api.restock(r.item_id, 10).then(load)}>+10</button></td>}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
