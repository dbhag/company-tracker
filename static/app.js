let _debounceTimer = null;

function debounceLoad() {
  clearTimeout(_debounceTimer);
  _debounceTimer = setTimeout(load, 350);
}

function fmt_amount(usd) {
  if (!usd) return '—';
  if (usd >= 1e9) return '$' + (usd / 1e9).toFixed(1) + 'B';
  if (usd >= 1e6) return '$' + (usd / 1e6).toFixed(1) + 'M';
  if (usd >= 1e3) return '$' + (usd / 1e3).toFixed(0) + 'K';
  return '$' + usd;
}

function fmt_headcount(min, max) {
  if (min == null && max == null) return '—';
  if (min === max || max == null) return (min || '?') + '+';
  return `${min}–${max}`;
}

function fmt_round(r) {
  if (!r || r === 'unknown') return '—';
  return r.replace('_', ' ').replace(/\b\w/g, c => c.toUpperCase());
}

function fmt_date(d) {
  if (!d) return '—';
  return new Date(d + 'T00:00:00').toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' });
}

async function load() {
  const search = document.getElementById('search').value.trim();
  const minAmountM = parseFloat(document.getElementById('min-amount').value) || 0;
  const minHeadcount = parseInt(document.getElementById('min-headcount').value) || 0;
  const daysBack = document.getElementById('days-back').value;
  const aiOnly = document.getElementById('ai-only').checked;

  const params = new URLSearchParams({
    min_amount: minAmountM * 1e6,
    min_headcount: minHeadcount,
    days_back: daysBack,
    ai_only: aiOnly,
    search,
  });

  let data;
  try {
    const resp = await fetch('/companies?' + params);
    data = await resp.json();
  } catch (e) {
    console.error(e);
    return;
  }

  const tbody = document.getElementById('tbody');
  const empty = document.getElementById('empty');
  const count = document.getElementById('result-count');

  tbody.innerHTML = '';

  if (!data.companies || data.companies.length === 0) {
    empty.style.display = 'block';
    count.textContent = '';
    return;
  }

  empty.style.display = 'none';
  count.textContent = `${data.count} compan${data.count === 1 ? 'y' : 'ies'} found`;

  for (const c of data.companies) {
    const tr = document.createElement('tr');

    const nameCell = c.website
      ? `<a href="${escHtml(c.website)}" target="_blank" rel="noopener">${escHtml(c.name)}</a>`
      : escHtml(c.name);

    const descSnippet = c.description
      ? `<div class="company-desc">${escHtml(c.description.slice(0, 120))}${c.description.length > 120 ? '…' : ''}</div>`
      : '';

    const sourceLink = c.source_url
      ? ` <a href="${escHtml(c.source_url)}" target="_blank" rel="noopener" style="font-size:0.7rem;color:var(--muted);margin-left:6px">article ↗</a>`
      : '';

    const aiBadge = c.is_ai_native
      ? `<span class="badge badge-ai">✦ AI</span>`
      : `<span style="color:var(--muted);font-size:0.8rem">—</span>`;

    tr.innerHTML = `
      <td>
        <div class="company-name">${nameCell}${sourceLink}</div>
        ${descSnippet}
      </td>
      <td><span class="badge badge-round">${escHtml(fmt_round(c.round_type))}</span></td>
      <td class="amount">${escHtml(fmt_amount(c.funding_amount_usd))}</td>
      <td class="headcount">${escHtml(fmt_headcount(c.headcount_min, c.headcount_max))}</td>
      <td>${aiBadge}</td>
      <td class="date-cell">${escHtml(fmt_date(c.funding_date))}</td>
      <td class="location">${escHtml(c.location || '—')}</td>
    `;
    tbody.appendChild(tr);
  }
}

async function loadStats() {
  try {
    const resp = await fetch('/stats');
    const data = await resp.json();
    document.getElementById('s-total').textContent = data.total;
    document.getElementById('s-ai').textContent = data.ai_native;
    const pct = data.total ? Math.round((data.ai_native / data.total) * 100) : 0;
    document.getElementById('s-pct').textContent = pct + '%';
  } catch (e) { /* ignore */ }
}

async function runScrape() {
  const btn = document.getElementById('run-btn');
  btn.disabled = true;
  btn.innerHTML = '<span class="spinner"></span>Running…';

  openLog();

  try {
    await fetch('/run', { method: 'POST' });
  } catch (e) {
    appendLog('Error starting scrape: ' + e.message);
    btn.disabled = false;
    btn.textContent = 'Run Scrape';
    return;
  }

  const es = new EventSource('/run/stream');
  es.onmessage = (e) => {
    if (e.data === '[DONE]') {
      es.close();
      btn.disabled = false;
      btn.textContent = 'Run Scrape';
      load();
      loadStats();
      return;
    }
    appendLog(e.data);
  };
  es.onerror = () => {
    es.close();
    btn.disabled = false;
    btn.textContent = 'Run Scrape';
  };
}

function appendLog(line) {
  const el = document.getElementById('log-content');
  const div = document.createElement('div');
  if (line.startsWith('  ✓')) {
    div.className = 'log-ok';
  } else if (line.startsWith('  → Skipped') || line.startsWith('  ↻')) {
    div.className = 'log-skip';
  } else if (line.startsWith('\nDone')) {
    div.className = 'log-done';
  }
  div.textContent = line;
  el.appendChild(div);
  el.scrollTop = el.scrollHeight;
}

function openLog() {
  document.getElementById('log-content').innerHTML = '';
  document.getElementById('log-overlay').classList.add('show');
}

function closeLog() {
  document.getElementById('log-overlay').classList.remove('show');
}

function escHtml(str) {
  if (str == null) return '';
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

// Close modal on overlay click
document.getElementById('log-overlay').addEventListener('click', (e) => {
  if (e.target === e.currentTarget) closeLog();
});

// Initial load
load();
loadStats();
