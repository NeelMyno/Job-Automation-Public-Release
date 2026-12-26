() => {
  // Owner of the handover read-back: .claude/commands/wave.md stage 7.
  // Read this file and pass its whole text as the `function` argument of evaluate_script on every open tab,
  // save the JSON to .claude/tmp/forms/<tab>.json, then run:
  //   python3 scripts/fill_ready.py handover .claude/tmp/forms/<tab>.json --dossier <dossier>
  //
  // ONE read-back per tab carries everything the gate checks:
  //   url               full page URL (untruncated so query params and job ids stay intact)
  //   submitted         true when the page shows a submission confirmation
  //   scanned           how many visible fields were inspected
  //   unreadableFrames  count of visible iframes this script could not inspect (not swept)
  //   frameUrls         addresses of those iframes: a form inside one is read by opening its own address
  //   unreadableShadow  count of controls inside open shadow roots, which this script does not read
  //   asked             work-authorization questions printed on the page, matched against the fields at handover
  //   blanks            [kind, label, required] for every visible unanswered question
  //   fields            {label, value, kind} for every filled value (radios, selects, Yes/No, comboboxes emit selected text);
  //                     `unlabelled` is there when the page gave no question for it, only a code name
  //   files             {label, name, size, shown, picked?} for each file input (plus resume combobox picks with picked: true)
  //   fileNamesOnPage   file names printed as text on the page (for uploads that replace the file input)
  //   controlled        count of React-controlled fields inspected
  //   mismatched        controlled React fields where screen value differs from React state (will revert on next edit)
  const vis = el => {
    if (!el) return false;
    const r = el.getBoundingClientRect();
    const s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none';
  };
  const skip = el => /recaptcha|hcaptcha|captcha|g-recaptcha/i.test(
    (el.name || '') + (el.id || '') + (typeof el.className === 'string' ? el.className : '')
  );
  const clean = t => (t || '').replace(/\s+/g, ' ').trim();
  const CONTROLS = 'input:not([type=hidden]),select,textarea,[contenteditable=""],[contenteditable=true],[role=combobox],[aria-haspopup=listbox],[role=checkbox],[role=switch]';
  const BOX = 'input[type=checkbox],[role=checkbox],[role=switch]', ticked = c => c.tagName === 'INPUT' ? c.checked : c.getAttribute('aria-checked') === 'true';
  // A node's words without the controls inside it, so a label that wraps a <select> is not its option list.
  const linesOf = n => {
    const c = n.cloneNode(true);
    c.querySelectorAll('input,select,textarea,button,script,style,[role=listbox],[contenteditable],[class*=select__]').forEach(x => x.remove());
    c.querySelectorAll('br,p,div,li,ul,ol,td,th,tr,h1,h2,h3,h4,h5,h6,small,section').forEach(x => { x.before('\n'); x.after('\n'); });
    return c.textContent.split('\n').map(clean).filter(Boolean);
  };
  const words = n => linesOf(n).join(' ');
  const byIds = v => clean((v || '').split(/\s+/).map(i => (i && document.getElementById(i)?.innerText) || '').join(' '));
  // Words that sit beside a question without being one: "*", "Required", "Select one", "(optional)", a bare Yes or No.
  const NOTE = /^(?:[\W_\d]*|\(.*\)|\W*(?:(?:this (?:field|question) is )?(?:required|optional)(?: field)?|yes|no|n\/a|(?:please )?(?:select|choose|pick|check|tick|mark)(?: (?:an?|one|only|all|your|the|any|answer|option|options|response|from|below|that|appl(?:y|ies)|of|list|following))*)\W*)$/i;
  // An option that only invites a choice: "Select one", "-- Please select --", "Choose your state".
  // "Choose not to say" is an answer, and so is "Pick and pack".
  const PICK = /^\W*$|^\W*(?:please )?(?:(?:select|choose)\b(?!\W+(?:not|to)\b).{0,40}|pick(?:\W+(?:an?|one|your|the|from)\b.{0,40})?|(?:please )?make an? (?:selection|choice)|(?:nothing|none|no option|not) selected|no selection|please specify|start typing.{0,20}|(?:type to )?search(?:\W+(?:here|by|for)\b.{0,30})?)\W*$/i;
  const VISA = /sponsor|authori[sz]|visa\b|right to work|work permit|legally|citizen/i;
  // Page furniture, never a question of the application: a cookie notice, a language menu in the page's header.
  // A small form of its own in there, such as a newsletter box, is furniture too; the application's own form never is.
  const furniture = el => {
    const zone = el.closest('nav,header,footer,[class*=cookie i],[id*=cookie i],[id*=onetrust i],[class*=onetrust i],[class*=newsletter i],[id*=newsletter i]');
    const form = el.closest('form');
    if (!zone || !form) return !!zone;
    const size = n => [...n.querySelectorAll(CONTROLS)].filter(vis).length;
    return (zone.contains(form) || form === zone) && size(form) < size(document) - size(form);
  };
  const readCombos = new Set();
  const isTrigger = el => el.tagName !== 'INPUT' && el.tagName !== 'SELECT' && (el.getAttribute('role') === 'combobox' || el.getAttribute('aria-haspopup') === 'listbox');
  // Yes / No buttons that stand as a pair; a dropdown that shows "Yes" is not one of them.
  const yn = [...document.querySelectorAll('button,[role=button]')].filter(b => /^(yes|no)$/i.test(clean(b.innerText)) && vis(b) && !furniture(b) && !isTrigger(b));
  const pairs = [], paired = new Set();
  yn.forEach(b => {
    if (paired.has(b)) return;
    for (let n = b.parentElement, up = 0; n && up < 4; n = n.parentElement, up++) {
      const bs = yn.filter(x => n.contains(x) && !paired.has(x));
      if (bs.length < 2) continue;
      if (clean(bs[0].innerText).toLowerCase() !== clean(bs[1].innerText).toLowerCase()) {
        pairs.push({ bs: bs.slice(0, 2), box: n });
        paired.add(bs[0]).add(bs[1]);
      }
      return;
    }
  });
  // Some forms keep a bare, unlabelled checkbox beside such a pair to carry its value: the pair is what is read.
  const shadow = c => c.type === 'checkbox' && !(c.labels && [...c.labels].some(l => words(l))) && pairs.some(p =>
    (!/^(FORM|BODY)$/.test(p.box.tagName) && p.box.contains(c)) || p.bs[1].nextElementSibling === c || p.bs[0].previousElementSibling === c);
  // Everything a person answers with. A wrapper around another control is not one itself, and neither is a hidden twin.
  const ctls = [...new Set([...document.querySelectorAll(CONTROLS + ',[role=radio]'), ...paired])]
    .filter((c, _, all) => !shadow(c) && c.getAttribute('aria-hidden') !== 'true' && !all.some(o => o !== c && c.contains(o)));
  const holds = (n, els = []) => ctls.some(c => (c === n || n.contains(c)) && !els.some(e => e === c || e.contains(c)));
  const asks = t => !!t && !NOTE.test(t);
  // Of several texts around one control, the one that is its question: it ends in a question mark, or it alone is
  // about the right to work. "Not sure? Ask our team." is neither.
  const question = ts => ts.find(t => /\?["'\s*]*(?:\(?required\)?)?\W*$/i.test(t)) || (ts.filter(t => VISA.test(t)).length === 1 && ts.find(t => VISA.test(t))) || '';
  // The question printed just above a control that has no label of its own. Stops at another control.
  // `skipText` holds a group's own option words, which are never its question.
  const textBefore = (els, skipText = []) => {
    const pick = /^(radio|checkbox)$/.test(els[0].type || '') || /^(SELECT|BUTTON)$/.test(els[0].tagName) || !/^(INPUT|TEXTAREA)$/.test(els[0].tagName);
    const real = t => asks(t) && !skipText.includes(t);
    for (let n = els[0], up = 0; n && up < 6 && !/^(FORM|BODY)$/.test(n.tagName); n = n.parentElement, up++) {
      if (holds(n, els)) return '';
      const found = [];  // nearest first
      for (let p = n.previousSibling; p && found.length < 3; p = p.previousSibling) {
        if (p.nodeType === 3 && real(clean(p.textContent))) found.push(clean(p.textContent));
        if (p.nodeType !== 1) continue;
        if (els.some(e => p.contains(e))) continue;
        if (holds(p)) {
          if (els.includes(p)) continue;
          if (found.length) break;
          return '';
        }
        const own = els.some(e => e.id && p.matches(`label[for="${CSS.escape(e.id)}"]`));
        if (!own && real(words(p))) {
          found.push(...linesOf(p).filter(real).reverse());
          if (/^H[1-6]$/.test(p.tagName)) break;  // a heading opens its own section
        }
      }
      // Help text may stand between a question and its answers, and not every question has a question mark, so the
      // nearest text is the question only when it reads as one; otherwise it is kept together with what is above it.
      found.splice(4);
      if (found.length) {
        if (!pick) return found[0];
        return question(found) || found.map(t => t.slice(0, 700)).reverse().join(' ');
      }
    }
    return '';
  };
  // A box that holds several questions names none of them.
  const oneQuestion = box => {
    const cs = ctls.filter(c => box.contains(c) && !/^(radio|checkbox)$/.test(c.type || c.getAttribute('role') || '') && !paired.has(c));
    const rs = new Set([...box.querySelectorAll('input[type=radio]')].map(r => r.name));
    const picks = rs.size + pairs.filter(p => box.contains(p.bs[0])).length + box.querySelectorAll('[role=radiogroup]:not(:has(input))').length
      + cs.filter(c => c.tagName === 'SELECT' || isTrigger(c)).length;
    return cs.length <= 3 && picks <= 1;
  };
  const nameOnly = new Set();  // controls whose question could not be read: only the code name was left
  const fallback = (el, els) => {
    const t = textBefore(els);
    if (!t) nameOnly.add(el);
    return t || clean(el.name || '');
  };
  // A list button's name often carries its own answer: "Can you drive? Yes Required" is "Can you drive?".
  const ownName = (t, el) => {
    if (!isTrigger(el)) return t;
    const cut = s => s.replace(/[\s,:-]*\brequired\b\W*$/i, '').trim(), shown = clean(el.innerText);
    t = cut(t);
    return shown && (t === shown || t.endsWith(' ' + shown)) ? cut(t.slice(0, -shown.length).trim()) : t;
  };
  // The label the page's own code ties to this control, or ''.
  const ownLabel = el => {
    if (isTrigger(el) || (!/^(radio|checkbox|button|submit)$/.test(el.type || '') && el.tagName !== 'BUTTON')) {
      for (const l of el.labels || (el.id ? document.querySelectorAll(`label[for="${CSS.escape(el.id)}"]`) : [])) if (asks(words(l))) return words(l);
      const wrap = !el.labels && el.closest('label');
      if (wrap && asks(words(wrap))) return words(wrap);
      const aria = ownName(byIds(el.getAttribute('aria-labelledby')) || clean(el.getAttribute('aria-label')), el);
      if (asks(aria) && !/^(select|choose|search|type here|open)\b.{0,12}$/i.test(aria)) return aria;
    }
    return '';
  };
  const labelOf = el => {
    const own = ownLabel(el);
    if (own) return own;
    if (el.tagName === 'SELECT' || isTrigger(el)) return groupLabel(el);
    const fs = el.closest('fieldset');
    if (fs && fs.querySelector('legend') && oneQuestion(fs)) return clean(fs.querySelector('legend').innerText);
    const box = el.closest('[class*=fieldEntry],fieldset,.field,[class*=question],[class*=Field],[data-testid]');
    const l = box && oneQuestion(box) && box.querySelector('label,legend,[class*=label]');
    return (l && asks(clean(l.innerText)) && clean(l.innerText)) || clean(el.placeholder) || fallback(el, [el]);
  };
  // A radio's own <label> is its option ("Yes"), so a group is named by its question.
  // A legend or heading over several questions names none of them; one over a single question may still be only a
  // section title ("Eligibility"), so the words that end in a question mark win, else title and text are kept together.
  const groupLabel = (el, els = [el]) => {
    const fs = el.closest('fieldset'), lg = fs && oneQuestion(fs) && fs.querySelector('legend');
    const rg = el.closest('[role=radiogroup],[role=group]');
    const aria = rg && oneQuestion(rg) && (byIds(rg.getAttribute('aria-labelledby')) || clean(rg.getAttribute('aria-label')));
    const box = el.closest('[class*=fieldEntry],.field,[class*=question],[class*=Field],[data-testid]');
    const l = box && oneQuestion(box) && box.querySelector('legend,[class*=label],label:not(:has(input))');
    const own = l && els.some(e => (l.htmlFor && l.htmlFor === e.id) || l.contains(e));
    const opts = els.map(e => e.tagName === 'INPUT' ? optionText(e) : clean(e.innerText));
    const near = textBefore(els, opts);
    const all = [...new Set([aria, lg && clean(lg.innerText), l && !own && clean(l.innerText), near])].filter(asks);
    const asked = question(all);
    if (asked) return asked;
    const title = all.find(t => t !== near);
    if (title && near && !near.includes(title) && !title.includes(near)) return `${title}: ${near}`;
    if (all.length) return all[0];
    nameOnly.add(el);
    return clean(el.name || '');
  };
  // `unlabelled` marks a field whose question was not read: handover stops on it until a person's words replace it.
  const put = (el, f) => fields.push(nameOnly.has(el) || !f.label ? { ...f, unlabelled: f.label } : f);
  const optionText = el => {
    const l = (el.id && document.querySelector(`label[for="${CSS.escape(el.id)}"]`)) || el.closest('label');
    if (l && clean(l.innerText)) return clean(l.innerText);
    const own = byIds(el.getAttribute('aria-labelledby')) || clean(el.getAttribute('aria-label')) || (el.tagName === 'INPUT' ? '' : clean(el.innerText));
    if (own) return own;
    if (!/^\W*(?:on|off|true|false|\d*)\W*$/i.test(el.value || '')) return clean(el.value);
    // A raw value ("1") on a page that prints the option's words beside the button. Before or after it, whichever side
    // the whole group uses; when both sides have words, neither is taken and the raw value stands for a person to read.
    const set = el.name && el.tagName === 'INPUT' ? [...document.querySelectorAll(`input[type=${el.type}]`)].filter(x => x.name === el.name) : [el];
    const side = (x, way) => {
      for (let n = x[way]; n; n = n[way]) {
        if (n.nodeType === 1 && (!(/^inline/.test(getComputedStyle(n).display) || /flex|grid/.test(getComputedStyle(n.parentElement).display)) || n.tagName === 'BR' || holds(n))) return '';
        if (clean(n.textContent)) return n.nodeType === 8 ? '' : clean(n.textContent);
      }
      return '';
    };
    const before = set.map(x => side(x, 'previousSibling')), after = set.map(x => side(x, 'nextSibling')), at = set.indexOf(el);
    if (after.every(Boolean) && !before[0]) return after[at];
    if (before.every(Boolean) && !after[after.length - 1]) return before[at];
    return clean(el.value);
  };
  const sigOf = el => /signature/i.test(el.closest('[role=region]')?.getAttribute('aria-label') || '') ? 'E-Signature: ' : '';

  const blanks = [], fields = [];
  let scanned = 0;

  // Text inputs, date inputs, and textareas.
  document.querySelectorAll('input[type=text],input[type=email],input[type=tel],input[type=url],input[type=number],input[type=date],input[type=month],input[type=week],input[type=time],input[type=datetime-local],input[type=search],input[type=password],input:not([type]),textarea').forEach(el => {
    if (!vis(el) || skip(el) || furniture(el) || el.closest('[class*=select__],[class*=Select],.chosen-container') || el.getAttribute('role') === 'combobox' || el.getAttribute('aria-hidden') === 'true') return;
    scanned++;
    const lab = sigOf(el) + labelOf(el);
    if (!el.value.trim()) blanks.push(['text', lab.slice(0, 1000), !!el.required || el.getAttribute('aria-required') === 'true']);
    else put(el, { label: lab.slice(0, 2000), value: el.type === 'password' ? '(filled)' : el.value, kind: el.tagName === 'TEXTAREA' ? 'textarea' : 'text' });
  });

  // Rich-text editors (contenteditable). An empty one is a blank when it has a question or is required;
  // an unlabelled optional one is page furniture.
  document.querySelectorAll('[contenteditable=""],[contenteditable=true],[contenteditable=plaintext-only]').forEach(el => {
    if (!vis(el) || (el.parentElement && el.parentElement.closest('[contenteditable]'))) return;
    const lab = labelOf(el), must = el.getAttribute('aria-required') === 'true' || /\*\s*$/.test(lab);
    if (!clean(el.innerText) && !lab && !must) return;
    scanned++;
    if (clean(el.innerText)) put(el, { label: lab.slice(0, 2000), value: el.innerText.trim(), kind: 'textarea' });
    else blanks.push(['editor', lab.slice(0, 1000), must]);
  });

  // Native <select>, including Chosen.js where the real <select> is hidden behind a visible .chosen-container.
  document.querySelectorAll('select').forEach(el => {
    const chosen = el.nextElementSibling && el.nextElementSibling.classList.contains('chosen-container');
    const twin = el.nextElementSibling && el.nextElementSibling.classList.contains('select2');
    if (!vis(el) && !((chosen || twin) && vis(el.nextElementSibling))) return;
    if (el.getAttribute('aria-hidden') === 'true' && !twin) return;  // the hidden copy a styled list keeps
    scanned++;
    const lab = (chosen && el.dataset.placeholder) ? clean(el.dataset.placeholder) : labelOf(el);
    if (!el.value || PICK.test(clean(el.selectedOptions[0]?.text))) blanks.push(['select', lab.slice(0, 1000), !!el.required || el.getAttribute('aria-required') === 'true']);
    else put(el, { label: lab.slice(0, 2000), value: clean(el.selectedOptions[0]?.text || el.value), kind: 'select' });
  });

  // Radio groups. Key nameless radios uniquely (by enclosing group or id/index) so unrelated groups never collide.
  const groups = {};
  let anonIdx = 0;
  document.querySelectorAll('input[type=radio]').forEach(r => {
    let k;
    if (r.name) k = 'name:' + r.name;
    else {
      const box = r.closest('fieldset,[role=radiogroup]');
      if (box) {
        if (!box.dataset._fbRadioKey) box.dataset._fbRadioKey = 'box:' + (++anonIdx);
        k = box.dataset._fbRadioKey;
      } else {
        k = 'id:' + (r.id || (++anonIdx));
      }
    }
    (groups[k] = groups[k] || []).push(r);
  });
  Object.values(groups).forEach(g => {
    if (!(g.some(vis) || g.some(r => vis(r.parentElement)))) return;
    scanned++;
    const lab = groupLabel(g[0], g);
    const on = g.find(r => r.checked);
    if (!on) blanks.push(['radio', lab.slice(0, 1000), g.some(r => r.required)]);
    else put(g[0], { label: lab.slice(0, 2000), value: optionText(on), kind: 'radio' });
  });

  // ARIA radiogroups built from non-input buttons.
  // Some pages leave the group's own role out: then the nearest box around two of them is the group.
  const loose = new Set([...document.querySelectorAll('[role=radio]')].filter(r => r.tagName !== 'INPUT' && !r.closest('[role=radiogroup]')).map(r => {
    let n = r.parentElement;
    while (n && n.querySelectorAll('[role=radio]').length < 2) n = n.parentElement;
    return n && !/^(FORM|BODY|HTML)$/.test(n.tagName) ? n : null;
  }).filter(Boolean));
  [...document.querySelectorAll('[role=radiogroup]'), ...loose].forEach(g => {
    const rs = [...g.querySelectorAll('[role=radio]')].filter(r => r.tagName !== 'INPUT' && !r.querySelector('input[type=radio]'));
    if (!rs.length || !vis(g)) return;
    scanned++;
    const lab = groupLabel(rs[0], rs);
    const on = rs.find(r => r.getAttribute('aria-checked') === 'true');
    if (!on) blanks.push(['radio', lab.slice(0, 1000), g.getAttribute('aria-required') === 'true']);
    else put(rs[0], { label: lab.slice(0, 2000), value: clean(on.getAttribute('aria-label') || on.innerText), kind: 'radio' });
  });

  // Yes/No button pairs (Ashby and similar).
  pairs.forEach(({ bs }) => {
    const lab = groupLabel(bs[0], bs);
    if (nameOnly.has(bs[0]) && !bs[0].closest('form')) return;  // page furniture, such as a cookie notice
    scanned++;
    // What the page says in its own state attributes comes first; class names count only when it says nothing there.
    // "inactive", "not-selected" and Tailwind's "active:scale-95" are not a chosen button, and two chosen ones are none.
    const said = x => {
      for (const a of ['aria-pressed', 'aria-checked', 'aria-selected']) if (/^(true|false)$/.test(x.getAttribute(a) || '')) return x.getAttribute(a) === 'true';
      return /^(on|checked|active|selected)$/.test(x.dataset.state || '') ? true : /^(off|unchecked|inactive|unselected)$/.test(x.dataset.state || '') ? false : null;
    };
    const styled = x => (typeof x.className === 'string' ? x.className : '').split(/\s+/).filter(t => !/[:[]/.test(t)).some(t => {
      const w = t.replace(/([a-z])([A-Z])/g, '$1-$2').toLowerCase().split(/[-_]+/);
      return w.some((p, i) => /^(active|selected|checked)$/.test(p) && !/^(in|un|not|non|de|no)$/.test(w[i - 1] || ''));
    });
    const told = bs.some(x => said(x) !== null), chosen = bs.filter(x => told ? said(x) : styled(x));
    const on = chosen.length === 1 ? chosen[0] : null;
    if (!on) blanks.push(['yesno', lab.slice(0, 1000), true]);
    else put(bs[0], { label: lab.slice(0, 2000), value: on.innerText.trim(), kind: 'yesno' });
  });

  // react-select comboboxes. Ignore plain inputs (Bootstrap form-control) and Tailwind arbitrary values.
  document.querySelectorAll('[class*=select__control],[class*=-control]').forEach(c => {
    if (!vis(c) || /^(INPUT|TEXTAREA|SELECT|BUTTON)$/.test(c.tagName)) return;
    if (![...c.classList].some(t => /(?:-|__)control$/.test(t))) return;
    const box = c.querySelector('input[role=combobox],input[aria-autocomplete],[aria-haspopup=listbox]');
    if (!box && !/select__control/.test(typeof c.className === 'string' ? c.className : '')) return;
    scanned++;
    readCombos.add(c);
    const has = c.querySelector('[class*=single-value],[class*=singleValue],[class*=multi-value],[class*=multiValue]');
    const inp = c.querySelector('input'), tied = inp ? ownLabel(inp) : '', lab = tied || groupLabel(c), at = tied ? inp : c;
    const needed = !!inp && (inp.required || inp.getAttribute('aria-required') === 'true') || /\*\s*$/.test(lab);
    if (!has) blanks.push(['combo', lab.slice(0, 1000), needed]);
    else put(at, { label: lab.slice(0, 2000), value: clean(has.parentElement.innerText), kind: 'combo' });
  });

  // Checkboxes. Boxes that sit together under one question are one field, in a fieldset or not; a Yes/No pair reads
  // like radios. A box that is itself a statement ("I agree ...") is read on its own as well.
  const must = c => c.required || c.getAttribute('aria-required') === 'true';
  const groupsOf = new Map();  // the box (or shared name) that holds a question's checkboxes -> those checkboxes
  const yesNo = c => /^(yes|no)$/i.test(optionText(c));
  const seenBoxes = [...document.querySelectorAll(BOX)].filter(c => !skip(c) && !shadow(c) && !furniture(c)
    && c.getAttribute('aria-hidden') !== 'true' && !(c.tagName !== 'INPUT' && c.querySelector('input[type=checkbox]')) && (vis(c) || (vis(c.parentElement) && c.labels && c.labels.length)));
  let last = null;
  seenBoxes.forEach((c, i) => {
    const fs = c.closest('fieldset'), prev = seenBoxes[i - 1];
    let n = c.parentElement, up = 0;
    while (n && up < 6 && n !== fs && !/^(FORM|BODY)$/.test(n.tagName) && seenBoxes.filter(x => n.contains(x)).length < 2) { n = n.parentElement; up++; }
    let key = !n || up >= 6 || /^(FORM|BODY)$/.test(n.tagName) ? c : n;
    if (key === c && c.name && seenBoxes.filter(x => x.name === c.name).length > 1) key = 'name:' + c.name;
    if (key === c && prev && yesNo(c) && groupsOf.has(prev) && groupsOf.get(prev).length === 1 && yesNo(prev)
      && optionText(prev).toLowerCase() !== optionText(c).toLowerCase()) key = prev;  // a loose Yes / No pair
    if (!groupsOf.has(key)) groupsOf.set(key, []);
    groupsOf.get(key).push(c);
  });
  for (const [key, cb] of [...groupsOf]) {  // a second column of the same list has no question of its own
    if (!key.tagName || key === cb[0]) { last = null; continue; }
    if (last && !textBefore(cb, cb.map(optionText)) && groupsOf.get(last)[0].closest('fieldset') === cb[0].closest('fieldset')
      && last.parentElement.contains(key)) { groupsOf.get(last).push(...cb); groupsOf.delete(key); } else last = key;
  }
  groupsOf.forEach(cb => {
    const fs = cb[0].closest('fieldset'), on = cb.filter(ticked);
    const alone = cb.length === 1 && !fs && !yesNo(cb[0]);  // one statement box, not an answer to a question
    const lab = alone ? '' : groupLabel(cb[0], cb), named = !alone && !nameOnly.has(cb[0]);
    const kind = cb.length <= 2 && cb.every(yesNo) ? 'radio' : 'checkbox';
    const grouped = named && (fs || on.length || kind === 'radio' || /[?*:]|required/i.test(lab));
    if (grouped) {
      scanned++;
      if (on.length) put(cb[0], { label: lab.slice(0, 2000), value: on.map(optionText).join('; '), kind });
      else blanks.push([kind, lab.slice(0, 1000), /\*|\(required\)/i.test(lab) || cb.some(must)]);
    }
    cb.forEach(c => {
      const named = c.labels && [...c.labels].some(l => words(l));  // a bare box is known by the text above it
      const beside = optionText(c), text = named || !alone || (beside !== clean(c.value) && beside.length > 3) || c.tagName !== 'INPUT' && beside ? beside : groupLabel(c), consent = /consent|agree|acknowledg|privacy|gdpr|recruit|certif|confirm/i.test(text);
      if (yesNo(c)) return;
      // Beside a ticked box, only one marked required in the page's own code is still owed.
      const owed = grouped ? on.length > 0 && must(c) : must(c) || consent;
      // A statement about the right to work left unticked is an answer too: it says no to its own words.
      const unsaid = !ticked(c) && !must(c) && !owed && VISA.test(text) && !/\?/.test(text) && text.length > 14;
      if (unsaid) {
        if (!grouped) { scanned++; fields.push({ label: text.slice(0, 2000), value: 'unchecked', kind: 'checkbox' }); }
        return;
      }
      if (!grouped && ticked(c) && (!text || text === clean(c.value) || nameOnly.has(c)) && c.closest('form')) {  // its words were not read
        scanned++;
        fields.push({ label: text, value: 'checked', kind: 'checkbox', unlabelled: text });
        return;
      }
      if (ticked(c) ? !(consent || VISA.test(text) || (!grouped && must(c))) : !owed) return;
      if (!grouped) scanned++;
      if (ticked(c)) fields.push({ label: text.slice(0, 2000), value: 'checked', kind: 'checkbox' });
      else blanks.push(['checkbox', text.slice(0, 1000), must(c)]);
    });
  });

  // Every other visible combobox: a button or box that opens a list (Radix, MUI, Select2), or a type-ahead input.
  document.querySelectorAll('[role=combobox],[aria-haspopup=listbox]').forEach(cb => {
    if (!vis(cb) || skip(cb) || cb.closest('.select2') || furniture(cb) || readCombos.has(cb) || cb.closest('[role=listbox]')) return;
    if (cb.tagName === 'SELECT' || (cb.tagName !== 'INPUT' && cb.querySelector('input:not([type=hidden]),select,textarea'))) return;
    if ([...readCombos].some(x => x.contains(cb) || cb.contains(x))) return;
    let text = cb.tagName === 'INPUT' ? clean(cb.value) : clean(cb.innerText).replace(/[\u200b\ufeff]/g, '');
    const hint = clean(cb.getAttribute('title') || cb.getAttribute('aria-valuetext'));
    if (!text) text = hint;
    const code = /\+\d{1,4}\b/.test(text) || /flag|iti__|country-?code|dial/i.test(typeof cb.className === 'string' ? cb.className : '');
    if (code) { if (text) fields.push({ label: 'Phone country code', value: text.slice(0, 80), kind: 'combo' }); return; }
    // A type-ahead input often shows its choice beside itself and stays empty.
    if (!text && cb.tagName === 'INPUT') {
      for (let n = cb.parentElement, up = 0; n && up < 2 && !text; n = n.parentElement, up++) {
        if (n.querySelectorAll(CONTROLS).length > 1) break;
        const c = n.cloneNode(true);
        c.querySelectorAll('label,legend,input,svg,script,style,[role=listbox],[class*=placeholder],[class*=label],[aria-live]').forEach(x => x.remove());
        text = clean(c.textContent);
      }
    }
    if (text && (cb.hasAttribute('data-placeholder') || cb.querySelector('[data-placeholder]'))) text = '';
    const lab = labelOf(cb);
    if (/resume|résumé|\bcv\b/i.test(lab)) return;
    const need = cb.required || cb.getAttribute('aria-required') === 'true' || /\*\s*$/.test(lab);
    if (nameOnly.has(cb) && !need && (!text || PICK.test(text))) return;
    scanned++;
    if (!text || PICK.test(text)) blanks.push(['combo', lab.slice(0, 1000), need]);
    else put(cb, { label: lab.slice(0, 2000), value: text.slice(0, 200), kind: 'combo' });
  });

  // Resume combobox pickers (where an earlier upload shows only as aria-selected option).
  const picked = [];
  document.querySelectorAll('[role=combobox]').forEach(cb => {
    const by = (cb.getAttribute('aria-labelledby') || '').split(' ').map(i => document.getElementById(i)?.innerText || '').join(' ');
    const lab = clean(cb.getAttribute('aria-label') || by || labelOf(cb));
    if (!/resume|résumé|\bcv\b/i.test(lab)) return;
    let lb = document.getElementById((cb.getAttribute('aria-controls') || cb.getAttribute('aria-owns') || '').split(' ')[0]);
    for (let p = cb.parentElement, i = 0; !lb && p && i < 3; p = p.parentElement, i++) lb = p.querySelector('[role=listbox]');
    const opt = lb && lb.querySelector('[role=option][aria-selected=true]');
    const text = clean(opt ? (opt.innerText || opt.getAttribute('aria-label')) : (/\.(pdf|docx?|rtf|txt)\b/i.test(cb.value || '') ? cb.value : ''));
    if (!text) return;
    const m = text.match(/^(.*?\.(?:pdf|docx?|rtf|txt))(?=\s|$)/i);
    picked.push({ label: lab.slice(0, 120), name: m ? m[1].trim() : text.slice(0, 120), size: null, picked: true });
  });

  // A file name the page prints beside this one upload, when it shows the name and leaves the input empty.
  const shownBeside = f => {
    for (let n = f.parentElement, up = 0; n && up < 4 && n !== document.body; n = n.parentElement, up++) {
      if (n.querySelectorAll('input[type=file]').length > 1 || n.tagName === 'FORM') return '';
      const m = clean(n.innerText).match(/[\w()-][\w .()-]{0,79}\.(?:pdf|docx?|rtf|txt|png|jpe?g)\b/i);
      if (m) return m[0];
    }
    return '';
  };
  const files = [...document.querySelectorAll('input[type=file]')].map(f => ({
    label: labelOf(f).slice(0, 120) || clean(f.closest('div')?.innerText).slice(0, 120),
    name: f.files[0] ? f.files[0].name : null,
    size: f.files[0] ? f.files[0].size : null,
    shown: f.files[0] ? '' : shownBeside(f),
    required: f.required || f.getAttribute('aria-required') === 'true'
  })).concat(picked);

  // Some forms replace the file input with text showing the uploaded filename (e.g. "File name.pdf uploaded successfully").
  const rawNames = (document.body.innerText.match(/(?:File\s+)?[\w .()-]{1,80}\.(pdf|docx?|rtf)\b/gi) || []).map(clean);
  const fileNamesOnPage = [...new Set(rawNames)].slice(0, 20);

  // Visible iframes were not swept: one this page cannot open, or one it can that holds form controls.
  const frames = [...document.querySelectorAll('iframe')].filter(f => {
    if (!vis(f)) return false;
    try {
      const d = f.contentDocument;
      return !d || !!d.querySelector('input:not([type=hidden]),textarea,select,[contenteditable=""],[contenteditable=true]')
        || d.designMode === 'on';
    } catch (e) { return true; }
  });
  const unreadableFrames = frames.length;

  // React persistence check: controlled fields whose screen value differs from state.
  const mismatched = [];
  let controlled = 0;
  document.querySelectorAll('textarea, input:not([type=hidden]):not([type=file]):not([type=checkbox]):not([type=radio])').forEach(el => {
    if (/recaptcha|captcha/i.test((el.name || '') + (el.id || ''))) return;
    const k = Object.keys(el).find(x => x.startsWith('__reactProps'));
    if (!k) return;
    const p = el[k];
    if (!p || !('value' in p) || p.value === undefined || p.value === null) return;
    controlled++;
    const state = String(p.value), shown = el.value;
    if (state !== shown) {
      mismatched.push({
        field: labelOf(el).slice(0, 70),
        shown: shown.slice(0, 45),
        stored: state.slice(0, 45),
        shownLen: shown.length,
        storedLen: state.length
      });
    }
  });

  // Work-authorization questions as the page prints them, so handover can tell when none of the fields was read as one.
  // Not every one ends in a question mark: a line printed just above a control counts without it.
  const above = [];
  {
    const w = document.createTreeWalker(document.body, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT);
    let lines = [], block = null;
    for (let n = w.nextNode(); n; n = w.nextNode()) {
      if (n.nodeType === 3) {
        const p = n.parentElement;
        if (!clean(n.textContent) || !p || /^(SCRIPT|STYLE|NOSCRIPT|OPTION|TITLE)$/.test(p.tagName) || !vis(p)) continue;
        let b = p;
        while (b.parentElement && /^inline/.test(getComputedStyle(b).display)) b = b.parentElement;
        if (b === block && lines.length) lines[lines.length - 1].t += n.textContent;
        else lines.push({ t: n.textContent, head: !!p.closest('h1,h2,h3,h4,h5,h6,legend') });
        block = b;
      } else if (ctls.includes(n)) {
        const run = lines.map(l => ({ t: clean(l.t), head: l.head })).filter(l => asks(l.t)).slice(-4);
        // A section title over a question that is itself about the right to work asks nothing of its own.
        above.push(...run.filter((l, i) => !(l.head && !/\?/.test(l.t) && run.slice(i + 1).some(x => VISA.test(x.t)))).map(l => l.t));
        lines = []; block = null;
      }
    }
  }
  // The words of an option are an answer, not a question; the field they belong to is read above.
  const options = new Set([...document.querySelectorAll('input[type=radio],[role=radio],' + BOX)].map(optionText));
  const asked = [...new Set([...document.body.innerText.split(/\n+/).map(clean).filter(t => /[?*]/.test(t)), ...above])]
    .filter(t => t.length > 14 && t.length < 2000 && VISA.test(t) && !options.has(t)).slice(0, 20);

  // Questions inside open shadow roots: this script does not read them, so it counts them.
  let unreadableShadow = 0;
  const dig = root => root.querySelectorAll('*').forEach(el => {
    if (!el.shadowRoot) return;
    unreadableShadow += [...el.shadowRoot.querySelectorAll(CONTROLS)].filter(c => vis(c) && !skip(c) && c.type !== 'submit' && c.type !== 'button').length;
    dig(el.shadowRoot);
  });
  dig(document);

  const seen = new Set();
  return {
    url: location.href,
    submitted: /successfully submitted|application (was )?received|received your submitted|thank you for applying/i.test(document.body.innerText),
    scanned,
    unreadableFrames,
    unreadableShadow,
    asked,
    frameUrls: frames.map(f => f.src).filter(Boolean).slice(0, 10),
    files,
    fileNamesOnPage,
    fileNameOnPage: fileNamesOnPage.length > 0,
    blanks: blanks.filter(b => { const k = b[0] + b[1]; return !seen.has(k) && seen.add(k); }),
    fields,
    controlled,
    mismatched
  };
}
