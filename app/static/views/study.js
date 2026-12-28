import { h, api, attempt, when, day, form, modal, toast, words, maths, localInput, iso, sure } from '../ui.js';
import { changed } from '../main.js';
import { refresh } from './home.js';
const post = (p, body) => api(p, { method: 'POST', body });
const pct = x => (x == null ? '–' : `${Math.round(x * 100)}%`);
const TYPES = ['handbook', 'syllabus', 'lecture', 'tutorial', 'worked_examples', 'past_paper', 'coursework_spec', 'marking_criteria', 'lab', 'notes', 'transcript', 'code', 'revision', 'other'];

export async function library(id, page) {
  if (id) return reader(id, page);
  const [c, jobs, folders, bad] = await Promise.all([api('/curriculum'), api('/jobs'), api('/library/folders'), api('/library/failures')]);
  const live = jobs.find(j => ['queued', 'running', 'cancelling'].includes(j.status));
  if (live) setTimeout(() => location.hash.startsWith('#/library') && !document.querySelector('#modal').open && changed(), 1500);
  const last = jobs[0], docRow = d => h('li', {}, h('a.main', { href: `#/library/${d.id}` }, d.title), h('span.small.muted', {}, [words(d.type), d.week, d.topic].filter(Boolean).join(' · ')), d.note && h('span.tag', { title: d.note }, 'check'), h('button.quiet', { onclick: () => editDoc(d) }, 'Edit'));
  return [h('div.head', {}, h('h1', {}, 'Library'), h('div.row', {}, h('button', { onclick: upload }, 'Upload files'), h('button.primary', { onclick: addFolder }, 'Add a folder'))),
    live ? h('div.card', {}, h('div.row.between', {}, h('strong', {}, live.status === 'cancelling' ? 'Stopping…' : live.kind === 'embed_library' ? 'Preparing meaning-based search' : 'Reading your files'), h('button', { onclick: refresh(() => post(`/jobs/${live.id}/cancel`)) }, 'Stop')), h('progress', { max: live.total || 1, value: live.done }), h('p.small.muted', {}, `${live.done} of ${live.total || '…'} · ${live.message}`))
      : last && ['failed', 'cancelled'].includes(last.status) ? h('div.notice', {}, h('p', {}, `The last import ${last.status === 'failed' ? 'failed' : 'was stopped'}: ${last.message}`)) : null,
    c.unassigned.length ? h('section.section', {}, h('h2', {}, `${c.unassigned.length} without a module`), h('p.muted', {}, 'I could not tell which module these belong to, so I left them for you.'), h('ul.list', {}, c.unassigned.map(docRow))) : null,
    c.modules.length ? c.modules.map(m => h('section.section', {}, h('div.row.between', {}, h('h2', {}, m.name), h('span.small.muted', {}, `${m.documents.length} documents · ${m.objectives.length} objectives · ${m.topics.length} topics`)),
      m.missing_weeks.length || m.missing_kinds.length ? h('p.small.warn', {}, `Not in your library: ${[...m.missing_weeks, ...m.missing_kinds].join(', ')}.`) : null,
      h('details', {}, h('summary', {}, 'Documents'), h('ul.list', {}, m.documents.map(docRow))),
      m.objectives.length ? h('details', {}, h('summary', {}, 'Learning objectives'), h('ul.list', {}, m.objectives.map(o => h('li', {}, h('span.main', {}, o.objective), h('a.small', { href: `#/library/${o.document_id}${o.page ? '/' + o.page : ''}` }, 'Source'))))) : null,
      m.topics.length ? h('details', {}, h('summary', {}, 'Topics'), h('ul.list', {}, m.topics.map(t => h('li', {}, h('button.quiet.main', { style: { textAlign: 'left', color: 'var(--ink)' }, onclick: () => topicBox(t) }, t.topic), h('span.tag', { class: t.state }, words(t.state)))))) : null)) : c.unassigned.length || live ? null : h('div.empty', {}, 'Nothing here yet. Add your university folder: subfolders become modules, and nothing is copied or changed.'),
    folders.length ? h('section.section', {}, h('h2', {}, 'Watched folders'), h('ul.list', {}, folders.map(f => h('li', {}, h('span.main', {}, f.path), h('span.small.muted', {}, f.last_scan_at ? `checked ${when(f.last_scan_at)}` : ''), h('button.quiet', { onclick: refresh(() => api(`/library/folders/${f.id}`, { method: 'DELETE' })) }, 'Stop watching'))))) : null,
    bad.length ? h('details.section', {}, h('summary', {}, `${bad.length} file(s) could not be read`), h('ul.list', {}, bad.map(b => h('li', {}, h('span.main', {}, b.path), h('span.small.muted', {}, b.detail))))) : null];
}
const close = () => document.querySelector('#modal').close();
function addFolder() {
  modal('Add a folder', h('p.muted', {}, 'Each subfolder becomes a module unless you name one. Unchanged files are skipped next time.'), form([['path', 'Full path', 'text', '', { required: true, placeholder: 'C:\\University\\Year 2' }], ['module', 'All one module? Name it'], ['academic_year', 'Academic year', 'text', '', { placeholder: '2026/27' }], ['watch', 'Keep up to date', 'select', '1', { options: [['1', 'Yes, watch for new files'], ['', 'No, import once']] }]], 'Import',
    async v => { await post('/library/folders', { path: v.path.trim().replace(/^"|"$/g, ''), module: v.module || null, academic_year: v.academic_year || null, watch: !!v.watch }); close(); changed(); }));
}
function upload() {
  modal('Upload files', form([['files', 'Files', 'file', '', { multiple: true, required: true }], ['module', 'Module'], ['academic_year', 'Academic year']], 'Upload', async () => {
    const el = document.querySelector('#modal form'), f = new FormData(el); for (const k of ['module', 'academic_year']) if (!f.get(k)) f.delete(k);
    const r = await api('/course/documents/bulk', { method: 'POST', form: f }); close(); changed();
    const no = r.files.filter(x => x.status !== 'ingested'); toast(`${r.files.length - no.length} added.`); if (no.length) modal('Some files were not added', no.map(x => h('p', {}, `${x.filename}: ${x.detail}`)));
  }));
}
function editDoc(d) {
  modal(d.title, form([['title', 'Title', 'text', d.title], ['module', 'Module', 'text', ''], ['week', 'Week', 'text', d.week || ''], ['topic', 'Topic', 'text', d.topic || ''], ['document_type', 'Type', 'select', d.type, { options: TYPES.map(t => [t, words(t)]) }]], 'Save',
    async v => { if (!v.module) delete v.module; await api(`/library/documents/${d.id}`, { method: 'PATCH', body: v }); close(); changed(); }), d.note && h('p.small.warn', {}, d.note),
  h('button.danger', { onclick: refresh(async () => { if (!sure('Remove this from Life OS? The file in your own folder is not touched.')) return; await api(`/course/documents/${d.id}`, { method: 'DELETE' }); close(); }) }, 'Remove from library'));
}
async function reader(id, page) {
  const d = await api(`/library/documents/${id}/text`), pdf = d.has_file && /\.pdf$/i.test(d.document.original_filename);
  const text = h('div.stack', {}, d.chunks.map(c => h('div', { id: `p${c.page}` }, h('p.small.muted', {}, [c.page && `Page ${c.page}`, c.section, c.kind !== 'text' && c.kind].filter(Boolean).join(' · ')), h('div.answer', {}, c.content))));
  setTimeout(() => page && text.querySelector(`#p${CSS.escape(page)}`)?.scrollIntoView(), 50);
  return [h('div.head', {}, h('div', {}, h('a', { href: '#/library' }, 'Library'), h('h1', {}, d.document.title), h('p.muted.small', {}, [d.document.module, words(d.document.document_type), d.document.week, d.document.extraction_note].filter(Boolean).join(' · '))), d.has_file && !pdf ? h('a', { href: `/api/library/documents/${id}/file` }, 'Open the original') : null),
    pdf ? h('div.doc', {}, h('iframe', { src: `/api/library/documents/${id}/file#page=${page || 1}`, title: d.document.title }), text) : text];
}
const topicBox = attempt(async t => {
  const m = await api(`/topics/map?module=${encodeURIComponent(t.module)}&topic=${encodeURIComponent(t.topic)}`);
  const part = (title, rows) => rows.length ? h('div', {}, h('h3', {}, title), h('ul.list', {}, rows.map(r => h('li', {}, r)))) : null;
  modal(t.topic, h('p', {}, h('span.tag', { class: t.state }, words(t.state)), ' ', t.reasons.join('; '), '.'), t.range ? h('p.small.muted', {}, `${t.correct_questions} of ${t.scored_questions} correct. Plausible range ${pct(t.range[0])} to ${pct(t.range[1])}. Evidence: ${t.evidence_strength}.`) : null, t.next_review ? h('p.small.muted', {}, `Next review ${day(t.next_review)}.`) : null,
    h('a', { href: `#/practice/${encodeURIComponent(t.topic)}`, onclick: close }, 'Practise this'), part('Sources', m.documents.map(d => h('a', { href: `#/library/${d.id}${d.page ? '/' + d.page : ''}`, onclick: close }, d.title))), part('Mistakes', m.mistakes.map(x => x.description)), part('Assessed in', m.assessments.map(a => `${a.title}, ${day(a.deadline)}`)), part('Tasks', m.tasks.map(x => x.title)));
});

const LABEL = { supported: null, weak: 'only loosely matches its source', unsupported: 'its source does not say this', number_not_in_source: 'contains a number that is not in its source', uncited: 'has no source', general_knowledge: null };
export async function ask() {
  const out = h('div.section'), mods = (await api('/curriculum')).modules;
  const show = r => out.replaceChildren(h('div.card.stack', {}, r.conflict_warning && h('div.notice', {}, h('p', {}, r.conflict_warning)), maths(r.answer),
    (r.claims || []).filter(c => LABEL[c.support]).length ? h('div.notice', {}, h('div', {}, h('strong', {}, 'Check these before relying on them'), (r.claims).filter(c => LABEL[c.support]).map(c => h('p.small', {}, `“${c.text.slice(0, 160)}” ${LABEL[c.support]}${c.missing_numbers?.length ? ` (${c.missing_numbers.join(', ')})` : ''}.`)))) : null,
    r.verification && h('p.small.muted', {}, r.verification), r.mode === 'extractive' && r.sources.length ? h('p.small.muted', {}, 'These are passages from your material. Connect a language model in Settings for full explanations.') : null, r.provider_failure && h('p.small.warn', {}, 'The language model did not give a usable answer, so I used your material directly.')),
  r.sources.length ? h('div.section', {}, h('h2', {}, 'Sources'), r.sources.map(s => h('details', {}, h('summary', {}, `[${s.source_id}] ${s.title}${s.page ? `, page ${s.page}` : ''} `, h('span.small.muted', {}, words(s.document_type)), s.security_flags.length ? h('span.tag.weak', {}, 'contains instructions, ignored') : null), h('div.excerpt', {}, s.content), h('a', { href: `#/library/${s.document_id}${s.page ? '/' + s.page : ''}` }, 'Open at this page')))) : null);
  const calc = h('div.excerpt', { hidden: true });
  return [h('h1', {}, 'Ask'), h('p.muted', {}, 'Answers come from your own course material, with the page they came from.'),
    form([['question', 'Question', 'textarea', '', { required: true, minlength: 3 }], ['module', 'Module', 'select', '', { options: [['', 'All modules'], ...mods.map(m => [m.name, m.name])] }], ['mode', 'How', 'select', 'course', { options: [['course', 'Course material only'], ['course_plus', 'Course material, then general knowledge'], ['problem', 'Solve step by step'], ['socratic', 'Question me instead'], ['exam', 'As an exam answer'], ['coursework', 'Guide me, don’t write it']] }]], 'Ask', async v => { out.replaceChildren(h('p.muted', {}, 'Reading your material…')); try { show(await post('/academic/ask', { ...v, module: v.module || null })); } catch (e) { out.replaceChildren(); throw e; } }), out,
    h('section.section', {}, h('h2', {}, 'Check a calculation'), h('p.muted.small', {}, 'Units are tracked. Define variables like “w = 5 kN/m, L = 4 m”.'),
      form([['op', 'What', 'select', 'evaluate', { options: [['evaluate', 'Work out a value'], ['dimensions', 'Check an equation’s units'], ['solve', 'Solve an equation'], ['equivalent', 'Check my working, one line per step'], ['differentiate', 'Differentiate'], ['integrate', 'Integrate']] }], ['expression', 'Expression', 'textarea', '', { required: true, placeholder: 'w*L^2/8' }], ['vars', 'Variables, or the unknown'], ['unit', 'Answer in']], 'Calculate', async v => {
        const pairs = Object.fromEntries((v.vars || '').split(',').map(x => x.split('=').map(y => y.trim())).filter(x => x.length === 2)), one = v.vars.trim() || 'x';
        const fields = { evaluate: { expression: v.expression, variables: pairs, unit: v.unit || null }, dimensions: { equation: v.expression, variables: pairs }, solve: { equations: v.expression.split('\n').filter(Boolean), variables: one.split(',').map(x => x.trim()) }, equivalent: { steps: v.expression.split('\n') }, differentiate: { expression: v.expression, variable: one }, integrate: { expression: v.expression, variable: one } }[v.op];
        const r = await post('/compute', { op: v.op, fields }); calc.hidden = false;
        calc.replaceChildren(r.latex ? maths(`$${r.latex}$`) : r.text, r.steps ? h('div', {}, r.steps.map(s => h('p', { class: s.equal ? 'good' : 'bad' }, `${s.from} → ${s.to}: ${s.equal ? 'equal' : 'not equal'}${s.counterexample ? `, e.g. at ${Object.entries(s.counterexample.at).map(([a, b]) => `${a}=${b}`)}: ${s.counterexample.before} becomes ${s.counterexample.after}` : ''}`))) : null, r.checked ? h('p.small.muted', {}, 'Checked by substituting back.') : null);
      }), calc)];
}

export async function practice(topic) {
  if (topic) return quiz(topic);
  const [s, hist] = await Promise.all([api('/learning/states'), api('/quiz/history')]);
  return [h('h1', {}, 'Practice'), form([['topic', 'Topic', 'text', '', { required: true, placeholder: 'bending moments' }]], 'Quiz me', async v => { location.hash = `#/practice/${encodeURIComponent(v.topic)}`; }),
    s.length ? h('div.section.scroll', {}, h('h2', {}, 'What the evidence says'), h('table', {}, h('tr', {}, ['Topic', 'State', 'Because', 'Likely range', 'Next review', ''].map(x => h('th', {}, x))), s.map(t => h('tr', {}, h('td', {}, h('button.quiet', { style: { padding: 0, color: 'var(--ink)', whiteSpace: 'normal', textAlign: 'left' }, onclick: () => topicBox(t) }, t.topic), h('div.small.muted', {}, t.module)), h('td', {}, h('span.tag', { class: t.state }, words(t.state))), h('td.small', {}, t.reasons.join('; ')),
      h('td', {}, t.range ? h('div', { title: `${pct(t.range[0])} to ${pct(t.range[1])}` }, h('div.range', {}, h('i', { style: { left: pct(t.range[0]), right: `${100 - Math.round(t.range[1] * 100)}%` } })), h('span.small.muted.num', {}, `${pct(t.range[0])}–${pct(t.range[1])}`)) : h('span.small.muted', {}, 'not tested')), h('td.small', {}, t.next_review ? day(t.next_review) : '–'), h('td', {}, h('a', { href: `#/practice/${encodeURIComponent(t.topic)}` }, 'Practise'))))), h('p.small.muted', {}, 'The range narrows as you answer more. A topic counts as demonstrated only after good results on two different days.')) : h('div.empty.section', {}, 'No topic has any evidence yet. Try a quiz above.'),
    hist.length ? h('details.section', {}, h('summary', {}, 'Recent answers'), h('ul.list', {}, hist.map(x => h('li', {}, h('span.main', {}, x.prompt), h('span.small', { class: x.correct ? 'good' : 'bad' }, x.correct ? 'right' : x.error || 'wrong'))))) : null];
}
async function quiz(topic) {
  const q = await post('/quiz', { topic, count: 5 }), root = h('div');
  if (!q.questions.length) return [h('h1', {}, topic), h('div.empty', {}, q.note, ' ', h('a', { href: '#/library' }, 'Go to Library'))];
  let i = 0, right = 0;
  const step = () => {
    if (i >= q.questions.length) { root.replaceChildren(h('div.now', {}, h('h2', {}, `${right} of ${q.questions.length} right`), h('p', {}, 'Your next review of this topic is scheduled from these answers.'), h('div.row', {}, h('button.primary', { onclick: () => changed() }, 'Another set'), h('a', { href: '#/practice' }, 'Back to topics')))); return; }
    const x = q.questions[i], t0 = Date.now(); let hints = 0, conf = null;
    const hintBox = h('div.muted'), after = h('div'), input = x.kind === 'explain' ? h('textarea', { rows: 5, 'aria-label': 'Your answer' }) : h('input', { 'aria-label': 'Your answer', autocomplete: 'off', placeholder: x.kind === 'numeric' ? 'e.g. 12.5 kN m' : '' });
    const rate = h('div.row', { role: 'group', 'aria-label': 'How sure are you?' }, h('span.muted', {}, 'How sure are you?'), [['Guessing', 1], ['Unsure', 2], ['Fairly', 3], ['Sure', 4], ['Certain', 5]].map(([l, v]) => h('button', { type: 'button', 'aria-pressed': 'false', onclick: e => { conf = v; rate.querySelectorAll('button').forEach(b => { b.setAttribute('aria-pressed', 'false'); b.style.borderColor = ''; }); e.target.setAttribute('aria-pressed', 'true'); e.target.style.borderColor = 'var(--accent)'; } }, l)));
    const next = h('button.primary', { onclick: () => { i++; step(); } }, i + 1 < q.questions.length ? 'Next question' : 'Finish');
    const source = s => s && h('details', {}, h('summary', {}, `${s.title}${s.page ? `, page ${s.page}` : ''}`), h('div.excerpt', {}, s.excerpt), h('a', { href: `#/library/${s.document_id}${s.page ? '/' + s.page : ''}` }, 'Open'));
    const send = attempt(async self => {
      const r = await post(`/quiz/${x.id}/answer`, { answer: input.value, confidence: conf, hints_used: hints, seconds: Math.round((Date.now() - t0) / 1000), self_mark: self });
      if (r.needs_self_mark) { check.hidden = true; after.replaceChildren(h('div.stack', {}, source(r.source) || h('p', {}, 'No source passage is linked.'), h('p', {}, 'Compare honestly. Did your answer cover it?'), h('div.row', {}, h('button', { onclick: () => send(true) }, 'Yes'), h('button', { onclick: () => send(false) }, 'No')))); after.querySelector('details')?.setAttribute('open', ''); return; }
      right += r.correct; input.disabled = true; check.hidden = true; rate.hidden = true; hintB.hidden = true;
      after.replaceChildren(h('div.stack', {}, h('h3', { class: r.correct ? 'good' : 'bad' }, r.correct ? 'Correct' : 'Not right'), !r.correct && r.diagnosis ? h('p', {}, h('strong', {}, 'Likely cause: '), `${r.diagnosis}.`) : null, r.expected && !r.correct ? h('p', {}, `Answer: ${r.expected}`) : null, r.method && h('p', {}, `Method: ${r.method}`), source(r.source), r.state && h('p.small.muted', {}, `${r.state.topic} is now “${words(r.state.state)}”: ${r.state.reasons.join('; ')}.`), h('div', {}, next)));
      next.focus();
    });
    const check = h('button.primary', {}, x.kind === 'explain' ? 'Show the source' : 'Check');
    const hintB = x.hints ? h('button', { type: 'button', onclick: attempt(async () => { const r = await api(`/quiz/${x.id}/hint/${hints}`); if (r.hint) { hints++; hintBox.append(h('p', {}, `Hint ${hints}: ${r.hint}`)); } if (hints >= x.hints) hintB.disabled = true; }) }, 'Hint') : h('span');
    root.replaceChildren(h('form.now.stack', { onsubmit: e => { e.preventDefault(); if (input.disabled) return; send(); } }, h('p.muted.small', {}, `Question ${i + 1} of ${q.questions.length} · ${x.origin === 'computed_template' ? 'calculated, not from your notes' : 'from your material'}`), h('p', { style: { fontSize: '1.15rem' } }, x.prompt), input, rate, hintBox, h('div.row', {}, check, hintB), after));
    input.focus();
  };
  step();
  return [h('div.head', {}, h('h1', {}, topic), h('a', { href: '#/practice' }, 'All topics')), root];
}

export async function gradesView() {
  const g = await api('/grades'), num = v => (v === '' ? null : +v);
  const edit = (a, module) => modal(a.id ? a.title : 'Add an assessment', form([['title', 'Title', 'text', a.title || '', { required: true }], ['module', 'Module', 'text', module || '', { required: true }], ['deadline', 'Date', 'datetime-local', localInput(a.deadline)], ['weight_percent', 'Worth (%)', 'number', a.weight_percent ?? '', { min: 0, max: 100, step: 'any' }], ['score_percent', 'Your mark (%)', 'number', a.score_percent ?? '', { min: 0, max: 100, step: 'any' }]], 'Save', async v => {
    const b = { ...v, deadline: iso(v.deadline), weight_percent: num(v.weight_percent), score_percent: num(v.score_percent) }; let id = a.id;
    if (!id) id = (await post('/academic/assessments', { module: b.module, title: b.title, deadline: b.deadline, weight_percent: b.weight_percent })).id;
    await api(`/assessments/${id}`, { method: 'PATCH', body: b }); close(); changed();
  }), a.id ? h('div.row', {}, h('button', { onclick: () => cwPlan(a.id) }, 'Break down the work'), h('button.danger', { onclick: refresh(async () => { if (!sure('Delete this assessment?')) return; await api(`/assessments/${a.id}`, { method: 'DELETE' }); close(); }) }, 'Delete')) : null);
  const setup = m => modal(m.module, form([['credits', 'Credits', 'number', m.credits ?? '', { step: 'any' }], ['study_year', 'Year of study', 'number', m.study_year ?? ''], ['target_mark', 'Target (%)', 'number', m.needed?.target ?? '', { min: 0, max: 100 }]], 'Save', async v => { await api('/modules', { method: 'PUT', body: { name: m.module, credits: num(v.credits), study_year: num(v.study_year), target_mark: num(v.target_mark) } }); close(); changed(); }));
  const d = g.degree;
  return [h('div.head', {}, h('h1', {}, 'Grades'), h('button.primary', { onclick: () => edit({}) }, 'Add assessment')),
    Object.entries(g.years).map(([y, v]) => h('p', {}, h('strong', {}, `Year ${y}: `), v.average_so_far != null ? `${v.average_so_far}% so far on ${v.based_on_credits} of ${v.credits} credits. ` : 'no marks yet. ', v.best_case != null ? `Final can be anywhere from ${v.worst_case}% to ${v.best_case}%.` : '')),
    d.available ? h('p', {}, h('strong', {}, 'Degree: '), `${d.worst_case}% to ${d.best_case}% (${d.worst_band} to ${d.best_band}). ${d.note}`) : g.modules.length ? h('p.small.muted', {}, d.reason) : null,
    g.modules.length ? g.modules.map(m => h('section.section', {}, h('div.row.between', {}, h('h2', {}, m.module), h('div.row', {}, m.credits ? h('span.small.muted', {}, `${m.credits} credits`) : null, h('button.quiet', { onclick: () => setup(m) }, 'Credits and target'))),
      h('p', {}, m.average_so_far != null ? `${m.average_so_far}% average on the ${m.marked_weight}% marked so far. ` : 'No marks yet. ', m.needed ? (m.needed.average_needed_on_rest == null ? (m.needed.possible ? 'Target met.' : 'Target missed.') : m.needed.possible ? `You need ${m.needed.average_needed_on_rest}% on the rest to reach ${m.needed.target}%.` : `${m.needed.target}% is no longer reachable; the best possible is ${m.best_case}%.`) : ''),
      m.warnings.map(w => h('p.small.warn', {}, w)), m.assessments.length ? h('table', {}, h('tr', {}, h('th', {}, 'Assessment'), h('th', {}, 'Date'), h('th.num', {}, 'Worth'), h('th.num', {}, 'Mark')), m.assessments.map(a => h('tr', {}, h('td', {}, h('button.quiet', { style: { padding: 0, color: 'var(--ink)', whiteSpace: 'normal', textAlign: 'left' }, onclick: () => edit(a, m.module) }, a.title), a.conflicts.map(c => h('div.small.warn', {}, `Your documents disagree on the ${c}.`))), h('td', {}, a.deadline ? day(a.deadline) : '–'), h('td.num', {}, a.weight_percent != null ? `${a.weight_percent}%` : '–'), h('td.num', {}, a.score_percent != null ? `${a.score_percent}%` : '–')))) : null)) : h('div.empty', {}, 'Assessments appear here when a handbook or brief is imported, or when you add one.')];
}
const cwPlan = attempt(async id => {
  const p = await api(`/assessments/${id}/plan`), kinds = ['deliverable', 'requirement', 'constraint', 'criterion', 'policy'];
  modal(p.title, h('p', {}, p.deadline ? `Due ${when(p.deadline)}. ` : '', `Effort is ${p.effort_basis}.`), p.missing.map(m => h('p.small.warn', {}, m)), p.ignored_instruction_like ? h('p.small.warn', {}, 'Some text in the brief looked like instructions to an AI. I ignored it.') : null,
    kinds.map(k => { const r = p.requirements.filter(x => x.kind === k); return r.length ? h('details', { open: k === 'deliverable' }, h('summary', {}, `${words(k)} (${r.length})`), h('ul.list', {}, r.map(x => h('li', {}, h('span.main', {}, x.text), h('span.small.muted', {}, x.page ? `p.${x.page}` : ''))))) : null; }),
    h('h3', {}, 'Proposed steps'), h('ol', {}, p.steps.map(s => h('li', {}, `${s.title.split(': ').pop()}: ${Math.round(s.minutes / 6) / 10} h, up to ${Math.round(s.high_minutes / 6) / 10} h${s.milestone_at ? `, by ${day(s.milestone_at)}` : ''}`))),
    form([['hours', 'Your own estimate, in hours', 'number', '', { min: 0.5, max: 300, step: 'any', placeholder: 'optional' }]], 'Create project and tasks', async v => { const r = await post(`/assessments/${id}/project${v.hours ? `?hours=${v.hours}` : ''}`); close(); location.hash = `#/projects/${r.id}`; }));
});
