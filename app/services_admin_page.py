PAGE = r'''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Propverse Services - Admin</title>
<style>
*{box-sizing:border-box}body{margin:0;font-family:Inter,Segoe UI,Roboto,Arial,sans-serif;background:#f6f6f6;color:#0b0b0c}
.wrap{max-width:1180px;margin:0 auto;padding:20px}
header{background:#0b0b0c;color:#fff;padding:16px 20px;display:flex;align-items:center;gap:14px}
header h1{font-size:18px;margin:0;font-weight:800;letter-spacing:-.3px}header .sp{flex:1}
button{font:inherit;cursor:pointer;border-radius:10px;border:1px solid #0b0b0c;background:#0b0b0c;color:#fff;padding:8px 14px;font-weight:700}
button.o{background:#fff;color:#0b0b0c}button.s{padding:5px 10px;font-size:12px}button:disabled{opacity:.5}
input,select{font:inherit;padding:10px 12px;border:1px solid #e3e3e5;border-radius:10px;background:#fff;min-width:0}
.login{max-width:380px;margin:80px auto;background:#fff;border:1px solid #e3e3e5;border-radius:20px;padding:28px}
.login h2{margin:0 0 4px;font-size:24px;letter-spacing:-.5px}.login p{color:#8e8e93;margin:0 0 18px}
.login input{width:100%;margin-bottom:10px}.err{color:#b3261e;font-weight:600;margin:8px 0;min-height:18px}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin:18px 0}
.card{background:#fff;border:1px solid #e3e3e5;border-radius:16px;padding:16px}
.card b{display:block;font-size:26px;letter-spacing:-.5px}.card span{color:#8e8e93;font-size:12.5px}
.card.dark{background:#0b0b0c;color:#fff}.card.dark span{color:#b5b5ba}
.tabs{display:flex;gap:8px;margin:6px 0 12px;flex-wrap:wrap;align-items:center}
.tab{background:#fff;color:#0b0b0c;border:1px solid #e3e3e5}.tab.on{background:#0b0b0c;color:#fff;border-color:#0b0b0c}
.bar{display:flex;gap:8px;margin-left:auto;flex-wrap:wrap}
table{width:100%;border-collapse:collapse;background:#fff;border:1px solid #e3e3e5;border-radius:16px;overflow:hidden;font-size:13.5px}
th{background:#f4f4f5;text-align:left;padding:11px 12px;font-size:11.5px;text-transform:uppercase;letter-spacing:.6px;color:#555}
td{padding:11px 12px;border-top:1px solid #eee;vertical-align:top}tr.new td{background:#fffbe6}
.tw{overflow-x:auto;border-radius:16px}.muted{color:#8e8e93;font-size:12px}
.chip{display:inline-block;padding:3px 10px;border-radius:20px;font-size:11.5px;font-weight:800;background:#f4f4f5;color:#3a3a3c}
.chip.completed,.chip.approved{background:#0b0b0c;color:#fff}.chip.in_progress{background:#3a3a3c;color:#fff}
.chip.accepted{border:1px solid #0b0b0c;background:#fff;color:#0b0b0c}.chip.cancelled,.chip.rejected{background:#eee;color:#8e8e93;text-decoration:line-through}
.tag{display:inline-block;border:1px solid #e3e3e5;border-radius:8px;padding:1px 7px;font-size:11.5px;margin:2px 3px 0 0}
.empty{padding:40px;text-align:center;color:#8e8e93}.row{display:flex;gap:6px;flex-wrap:wrap}
</style></head><body>
<div id="app"></div>
<script>
const API = location.pathname.replace(/\/services\/admin-panel.*$/, '');
let token = sessionStorage.getItem('pv_admin_token'), tab = 'bookings', seen = new Set(), first = true, timer = null;
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const money = v => v == null ? '-' : '₹' + Number(v).toLocaleString('en-IN');
const when = v => v ? new Date(v + (String(v).endsWith('Z') ? '' : 'Z')).toLocaleString('en-IN', {dateStyle:'medium', timeStyle:'short'}) : '-';
async function api(path, opt = {}) {
  const r = await fetch(API + path, {...opt, headers: {...(opt.headers || {}), ...(token ? {Authorization: 'Bearer ' + token} : {})}});
  if (r.status === 401) { logout(); throw new Error('Session expired'); }
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof d.detail === 'string' ? d.detail : 'Request failed (' + r.status + ')');
  return d;
}
function logout() { token = null; sessionStorage.removeItem('pv_admin_token'); clearInterval(timer); renderLogin(); }
function renderLogin(msg = '') {
  document.getElementById('app').innerHTML = `<div class="login"><h2>Propverse Admin</h2><p>Services dashboard</p>
  <input id="em" placeholder="Admin email" autocomplete="username"><input id="pw" type="password" placeholder="Password" autocomplete="current-password">
  <div class="err" id="err">${esc(msg)}</div><button style="width:100%" onclick="login()">Login</button></div>`;
  document.getElementById('pw').addEventListener('keydown', e => { if (e.key === 'Enter') login(); });
}
async function login() {
  const email = document.getElementById('em').value.trim(), password = document.getElementById('pw').value;
  const err = t => document.getElementById('err').textContent = t;
  try {
    let r = await fetch(API + '/auth/login', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({email, password})});
    if (r.status === 422 || r.status === 415 || r.status === 400)
      r = await fetch(API + '/auth/login', {method:'POST', headers:{'Content-Type':'application/x-www-form-urlencoded'}, body: new URLSearchParams({username: email, password})});
    const d = await r.json().catch(() => ({}));
    if (!r.ok) return err(typeof d.detail === 'string' ? d.detail : 'Wrong email or password');
    token = d.access_token || d.token;
    await api('/services/admin/summary');            // fails with 403 if this user is not an admin
    sessionStorage.setItem('pv_admin_token', token);
    start();
  } catch (e) { token = null; err(e.message === 'Admins only' ? 'This account is not an admin' : e.message); }
}
function start() {
  document.getElementById('app').innerHTML = `<header><h1>Propverse Services</h1><span class="muted" id="upd"></span><span class="sp"></span><button class="o s" onclick="logout()">Logout</button></header>
  <div class="wrap"><div class="cards" id="cards"></div>
  <div class="tabs"><button class="tab on" id="t-bookings" onclick="setTab('bookings')">Bookings</button><button class="tab" id="t-pros" onclick="setTab('pros')">Professionals</button>
  <div class="bar" id="bar"></div></div><div id="body"></div></div>`;
  first = true; seen = new Set(); setTab('bookings'); clearInterval(timer); timer = setInterval(refresh, 10000);
}
function setTab(t) { tab = t; document.getElementById('t-bookings').className = 'tab' + (t === 'bookings' ? ' on' : ''); document.getElementById('t-pros').className = 'tab' + (t === 'pros' ? ' on' : ''); refresh(); }
const F = {status: '', q: ''};
function bar() {
  const el = document.getElementById('bar');
  if (tab === 'bookings') el.innerHTML = `<select id="fs" onchange="F.status=this.value;refresh()"><option value="">All status</option>${['pending','accepted','in_progress','completed','cancelled'].map(s => `<option ${F.status===s?'selected':''} value="${s}">${s.replace('_',' ')}</option>`).join('')}</select><input id="fq" placeholder="Search title / name / #id" value="${esc(F.q)}" onkeydown="if(event.key==='Enter'){F.q=this.value;refresh()}">`;
  else el.innerHTML = `<select id="fs" onchange="F.status=this.value;refresh()"><option value="">All</option>${['pending','approved','rejected'].map(s => `<option ${F.status===s?'selected':''} value="${s}">${s}</option>`).join('')}</select>`;
}
async function refresh() {
  try {
    const sum = await api('/services/admin/summary');
    document.getElementById('cards').innerHTML = [
      ['New (pending)', sum.pending, true], ['Active', sum.accepted + sum.in_progress], ['Completed', sum.completed], ['Cancelled', sum.cancelled],
      ['Today new', sum.today_new], ['Revenue', money(sum.revenue_total)], ['Professionals online', sum.professionals.online + ' / ' + sum.professionals.approved],
      ['Awaiting approval', sum.professionals.pending]
    ].map(c => `<div class="card ${c[2] ? 'dark' : ''}"><b>${c[1]}</b><span>${c[0]}</span></div>`).join('');
    bar();
    if (tab === 'bookings') await renderBookings(); else await renderPros();
    document.getElementById('upd').textContent = 'Updated ' + new Date().toLocaleTimeString();
  } catch (e) { document.getElementById('body').innerHTML = '<div class="empty">' + esc(e.message) + '</div>'; }
}
async function renderBookings() {
  const p = new URLSearchParams(); if (F.status) p.set('status', F.status); if (F.q) p.set('q', F.q);
  const rows = await api('/services/admin/bookings?' + p);
  const fresh = new Set(rows.filter(b => !seen.has(b.id)).map(b => b.id));
  rows.forEach(b => seen.add(b.id));
  if (!rows.length) return document.getElementById('body').innerHTML = '<div class="empty">No bookings found</div>';
  document.getElementById('body').innerHTML = '<div class="tw"><table><tr><th>#</th><th>Service</th><th>Problem</th><th>Customer</th><th>Professional</th><th>Status</th><th>Amount</th><th>Created</th><th></th></tr>' +
    rows.map(b => `<tr class="${!first && fresh.has(b.id) ? 'new' : ''}"><td><b>${b.id}</b></td><td>${esc(b.service_type.replace('_',' '))}<div class="muted">${esc(b.priority)}</div></td>
    <td><b>${esc(b.title)}</b>${(b.issues || []).map(i => `<span class="tag">${esc(i)}</span>`).join('')}<div class="muted">${esc(b.address || '')}</div></td>
    <td>${esc(b.customer?.name)}<div class="muted">${esc(b.customer?.phone || '')}</div></td>
    <td>${b.technician ? esc(b.technician.name) + `<div class="muted">${esc(b.technician.phone || '')}</div>` : '<span class="muted">waiting</span>'}</td>
    <td><span class="chip ${b.status}">${b.status.replace('_',' ')}</span></td>
    <td>${money(b.price)}<div class="muted">${b.price != null ? b.payment_status + (b.payment_method ? ' · ' + b.payment_method : '') : ''}</div>${b.rating ? '<div class="muted">★ ' + b.rating + '</div>' : ''}</td>
    <td class="muted">${when(b.created_at)}</td>
    <td>${['pending','accepted','in_progress'].includes(b.status) ? `<button class="o s" onclick="cancelB(${b.id})">Cancel</button>` : ''}</td></tr>`).join('') + '</table></div>';
  first = false;
}
async function cancelB(id) {
  const reason = prompt('Reason for cancelling booking #' + id + ' (optional)'); if (reason === null) return;
  try { await api('/services/bookings/' + id + '/cancel', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({reason})}); refresh(); } catch (e) { alert(e.message); }
}
async function renderPros() {
  const rows = await api('/services/admin/technicians' + (F.status ? '?status=' + F.status : ''));
  if (!rows.length) return document.getElementById('body').innerHTML = '<div class="empty">No professionals yet</div>';
  document.getElementById('body').innerHTML = '<div class="tw"><table><tr><th>Name</th><th>Services</th><th>Experience</th><th>Area</th><th>Status</th><th>Documents</th><th></th></tr>' +
    rows.map(t => `<tr><td><b>${esc(t.name)}</b><div class="muted">${esc(t.phone || '')}</div></td><td>${t.skills.map(s => `<span class="tag">${esc(s.replace('_',' '))}</span>`).join('')}</td>
    <td>${t.experience_years} yrs</td><td>${esc(t.service_area)}</td><td><span class="chip ${t.verification_status}">${t.verification_status}</span>${t.online ? '<div class="muted">online</div>' : ''}</td>
    <td><div class="row">${['photo','id_proof','certificate'].map(k => t.documents.includes(k) ? `<button class="o s" onclick="viewDoc(${t.user_id},'${k}')">${k.replace('_',' ')}</button>` : '').join('') || '<span class="muted">none</span>'}</div></td>
    <td><div class="row">${t.verification_status !== 'approved' ? `<button class="s" onclick="setStatus(${t.user_id},'approved')">Approve</button>` : ''}${t.verification_status !== 'rejected' ? `<button class="o s" onclick="setStatus(${t.user_id},'rejected')">Reject</button>` : ''}</div></td></tr>`).join('') + '</table></div>';
}
async function setStatus(uid, status) { try { await api('/services/admin/technicians/' + uid + '/status', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({status})}); refresh(); } catch (e) { alert(e.message); } }
async function viewDoc(uid, kind) {
  try { const r = await fetch(API + '/services/admin/technicians/' + uid + '/documents/' + kind, {headers:{Authorization:'Bearer ' + token}});
    if (!r.ok) throw new Error('Document not found'); window.open(URL.createObjectURL(await r.blob()), '_blank'); } catch (e) { alert(e.message); }
}
if (token) { api('/services/admin/summary').then(start).catch(() => renderLogin()); } else renderLogin();
</script></body></html>'''
