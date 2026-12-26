export const meta = {
  name: 'application-review',
  description: 'Check a dossier against its sources and apply the findings, or check the master résumé.',
  whenToUse: 'After /wave step 5. Pass {repoRoot, company, role, dossier, meta?, apply?}. For /wave master-review pass {repoRoot, mode: "master", full?, resumePdf?}.',
  phases: [
    { title: 'Review', detail: 'Check the evidence and the rendered files.' },
    { title: 'Fold', detail: 'Apply the findings and record the result.' },
  ],
}

const A = typeof args === 'string' ? JSON.parse(args) : (args || {})
if (!A.repoRoot) throw new Error('application-review: pass args.repoRoot')
const repo = A.repoRoot
const MODE = A.mode === 'master' ? 'master' : 'dossier'
const SURFACES = ['prose', 'resume', 'structure']
const SURFACE_HELP = 'prose: cover, free-text answer, message or paste kit. resume: résumé or tailoring notes. structure: map, form value, file layout or other dossier record.'

const text = { type: 'string' }
const surface = { type: 'string', enum: SURFACES, description: SURFACE_HELP }
const FINDING_SCHEMA = {
  type: 'object',
  additionalProperties: false,
  required: ['lens', 'verdict', 'findings', 'reachItems', 'checks'],
  properties: {
    lens: text,
    verdict: { type: 'string', enum: ['SHIP', 'SHIP_WITH_EDITS', 'DO_NOT_SHIP'] },
    checks: { type: 'string', description: 'Commands, results, limits of the checks and any missing inputs.' },
    findings: {
      type: 'array',
      items: {
        type: 'object',
        additionalProperties: false,
        required: ['severity', 'surface', 'location', 'problem', 'fix', 'evidence'],
        properties: {
          severity: { type: 'string', enum: ['BLOCKER', 'HIGH', 'MEDIUM', 'LOW'] },
          surface,
          location: { type: 'string', description: 'File, field or line and the exact words at issue.' },
          problem: text,
          fix: { type: 'string', description: 'For prose give a source and direction or cut. For résumé and structure give the action or exact correction.' },
          evidence: text,
        },
      },
    },
    reachItems: {
      type: 'array',
      items: {
        type: 'object',
        additionalProperties: false,
        required: ['surface', 'location', 'proposedLine', 'whatIsActuallyTrue', 'whoCouldCheck', 'ifTheyCheck'],
        properties: {
          surface,
          location: text,
          proposedLine: text,
          whatIsActuallyTrue: text,
          whoCouldCheck: text,
          ifTheyCheck: text,
        },
      },
    },
    autonomyCalls: { type: 'array', items: text },
  },
}

const TRUTH_DIAL = `Apply .claude/rules/application-protocol.md §13.2 with CLAUDE.md §5 and
knowledge-base/12-application-answers.md §3. Run python3 scripts/canon.py --list.
Use the recorded facts for GREEN, put AMBER [REACH] in reachItems for the user's decision,
and flag RED conflicts as BLOCKER. Cite the exact evidence. Respect the user's first-hand
account of their work and check attributions to others against the stored sources.`

const OUTPUT_RULE = `Return structured output once. Set surface by the affected text, never by
a word in the folder name. Order findings by severity. Quote the affected text and name the
source. For prose give a direction with an F- or KB18- ID, a stored source or "cut".
Check the rendered files. Report missing evidence and incomplete checks explicitly.
Use SHIP only when the checks are complete and no correction or decision is needed.`

function reviewAgent(key, brief, model = 'opus', effort = 'high') {
  return agent(`${brief}\n${OUTPUT_RULE}\nSet lens to "${key}".`, {
    label: `review:${key}`,
    phase: 'Review',
    schema: FINDING_SCHEMA,
    agentType: 'dossier-reviewer',
    model,
    effort,
  })
}

phase('Review')

if (MODE === 'master') {
  const common = `Work from ${repo}. Read CLAUDE.md §0.1 and §5, then
.claude/rules/application-protocol.md §13.2. Use knowledge-base/00-facts.md,
knowledge-base/12-application-answers.md §3 and resume/README.md.
Read resume/resume.html. Resolve the master PDF from ${A.resumePdf
    ? JSON.stringify(A.resumePdf)
    : 'the single PDF directly inside resume/'}. If the choice is ambiguous or the PDF
is missing, report a BLOCKER and stop. Run python3 scripts/resume_gate.py on that PDF.
Read its text with pdftotext -layout (or PyMuPDF if that is missing) and compare it with the HTML. Report the exact
gate result and any open page item. ${TRUTH_DIAL}`

  const MLENSES = [
    {
      key: 'recruiter-6s',
      model: 'sonnet',
      effort: 'medium',
      brief: `Read the top third first. Report what a reader can identify in six seconds:
the role, recent work, dates and first evidence of fit. Check the order and visibility
of those facts against the user's target roles and the rendered page. Identify any
missing or obscured information and give its location.`,
    },
    {
      key: 'ats-format',
      model: 'sonnet',
      effort: 'medium',
      brief: `Check the extracted reading order, section headings, contact details,
employers, titles, dates and bullets. Use pdfinfo for page count and size. Identify
any text lost, split or reordered in extraction and any layout failure.`,
    },
    {
      key: 'honesty-master',
      brief: `Trace every master claim to the fact sheet or its cited evidence. Recalculate
numbers and check ownership, scope, dates, credentials and the difference between a
measured result and an estimate. Check claims beside links against their evidence.
Report anything the user would need to explain or approve under §13.2.`,
    },
  ]

  const changed = `Run git log -1 --format=%H -- resume/master-review.md.
If it returns a commit, run git diff against that commit for resume/resume.html,
including uncommitted changes. Check only changed lines for unsupported claims,
incorrect facts, hard restrictions and broken extraction or layout. Check linked
claims against projects/CLAIMS-MANIFEST.md where applicable. An empty diff needs
no line findings. If there is no prior review commit, use the whole master as the
initial set of lines and report that baseline. If Git fails, report the failure.
Give no optional edits. Return an empty reachItems array and flag any changed
line needing a decision in findings.`

  const reviews = A.full === true
    ? await parallel(MLENSES.map(lens => () =>
      reviewAgent(lens.key, `${common}\n${lens.brief}`, lens.model, lens.effort)))
    : [await reviewAgent('Changed-lines check', `${common}\n${changed}`)]

  const returned = reviews.filter(Boolean)
  const findings = returned.flatMap(r => r.findings.map(f => ({ ...f, lens: r.lens })))
  const mustFix = findings.filter(f => ['BLOCKER', 'HIGH'].includes(f.severity))
  const complete = returned.length === reviews.length
  return {
    mode: A.full === true ? 'master' : 'master-check',
    returned: complete,
    lensesReturned: returned.length,
    verdict: !complete || returned.some(r => r.verdict === 'DO_NOT_SHIP')
      ? 'DO_NOT_SHIP'
      : returned.some(r => r.verdict === 'SHIP_WITH_EDITS') ? 'SHIP_WITH_EDITS' : 'SHIP',
    verdicts: returned.map(r => ({ lens: r.lens, verdict: r.verdict })),
    checks: returned.map(r => r.checks),
    blockerCount: findings.filter(f => f.severity === 'BLOCKER').length,
    mustFix,
    optionalIdeas: findings.filter(f => !mustFix.includes(f)),
    reachItems: returned.flatMap(r => r.reachItems),
    recordAt: complete
      ? `The caller records the results at the top of resume/master-review.md under
## Changed-lines check with the local time from config.local_stamp() and the actual
master sha256: of the reviewed resume/resume.html. Preserve prior entries.
Record unresolved items. Ask the user before changing the master.`
      : 'A reviewer did not return. Leave the previous record in place.',
  }
}

const dossier = (A.dossier || '').replace(/\/$/, '')
if (!/^applications\/[^/\\]+$/.test(dossier) || /\/\.{1,2}$/.test(dossier)) {
  throw new Error('application-review: pass args.dossier as applications/<slug>')
}
const { company, role } = A
if (!company || !role) throw new Error('application-review: pass args.company and args.role')
const apply = A.apply !== false
const target = JSON.stringify({ company, role, dossier, meta: A.meta, resumePdf: A.resumePdf })

const COMMON = `Work from ${repo}. Target data: ${target}.
First run python3 scripts/writer_packet.py "${dossier}" --mode review.
Read every part it prints in one message. If the packet fails, report a BLOCKER
and DO_NOT_SHIP with the missing input. Use the packet for the rules and facts.
Read the dossier's jd-*.md, jd-map.md, application.md, README.md, pre-send-check.md,
resume/tailoring.md and resume/resume.html. Read the current answers, messages,
paste kits and cover note where present. Check the cover slot against the captured
fields. Inspect the actual résumé PDF and any cover and answer PDFs with pdftotext, or PyMuPDF if that is missing.
Use the supplied résumé PDF or the single PDF in the dossier's resume folder.
${TRUTH_DIAL}`

const HONESTY = {
  key: 'honesty-defensibility',
  brief: `Trace each claim to the evidence. Check the exact words, who did the work,
the extent of the work and every number. Recalculate results. Check company and
person quotes against the stored snapshots, including cover and answer attributions.
Check each change against the master with diff, including reordered bullets, selected
work and skills. Match each changed line to its JD row and source in ## Changed lines.
Check that GAP rows stay out of claims. Inspect the rendered text for discrepancies.
Run these commands from the repo root:
python3 scripts/resume_gate.py "${dossier}/resume/resume.html"
python3 scripts/resume_gate.py "${dossier}"
python3 scripts/fill_ready.py resume-current "${dossier}"
python3 scripts/verify_claims.py "${dossier}"
Report each result and the verify_claims NOT checked line verbatim. Give each failure
its own finding on the affected surface. A missing or mismatched résumé render is
a BLOCKER. Include the source for any claim that needs a decision.`,
}

const review = await reviewAgent(HONESTY.key, `${COMMON}\n${HONESTY.brief}`)
if (!review) return { mode: MODE, status: 'REVIEW FAILED', company, role, dossier, fold: null }

const { findings, reachItems } = review
const blockers = findings.filter(f => f.severity === 'BLOCKER')
const verdicts = [{ lens: review.lens, verdict: review.verdict }]
const result = {
  mode: MODE, company, role, dossier, verdicts, checks: review.checks,
  blockerCount: blockers.length, blockerFindings: blockers, reachCount: reachItems.length,
  findings, reachItems,
}
if (!apply) return { ...result, status: 'REVIEWED', fold: null }
if (review.verdict === 'DO_NOT_SHIP' && !findings.length && !reachItems.length) {
  return { ...result, status: 'REVIEW FAILED', fold: null }
}

function factFindings(review) {
  return {
    findings: review.findings.filter(f => f.surface === 'prose'),
    reach: review.reachItems.filter(item => item.surface === 'prose'),
  }
}

function reviseProse(facts) {
  return agent(`Work from ${repo} on ${target}. Run
python3 scripts/writer_packet.py "${dossier}" --mode prose and read all parts in one
message. Stop and report a packet failure. Apply the following directions to the
named prose only. Check each against the source. Correct the fact or hard restriction,
cut unsupported text and report any finding you decline with the exact source line.
For each unapproved reach item remove the line and quote it under "Cut for your yes:".
Leave all other sentences intact. Update the matching Sentence sources entries.
Render a changed cover with python3 scripts/render_cover.py "${dossier}"${A.meta
    ? ` --meta ${JSON.stringify(A.meta)}` : ''}. For a changed file answer use
the same command with --answer N for its field number. Inspect the resulting PDFs.
Run python3 scripts/fill_ready.py gates "${dossier}" --writing. Report each change,
cut, unresolved item and the gate result, including the NOT checked line.
Directions: ${JSON.stringify(facts)}`, {
    label: `fold-prose:${dossier.split('/').pop()}`,
    phase: 'Fold',
    agentType: 'writer',
    effort: 'high',
  })
}

phase('Fold')
const facts = factFindings(review)
const needsProse = facts.findings.length > 0 || facts.reach.length > 0
const proseFold = needsProse ? await reviseProse(facts) : null
if (needsProse && !proseFold) {
  return { ...result, status: 'REVIEW FAILED', proseFix: null, fold: null }
}

const structural = {
  findings: findings.filter(f => f.surface !== 'prose'),
  reachItems: reachItems.filter(item => item.surface !== 'prose'),
}
const fold = await agent(`Work from ${repo} on ${target}. Read CLAUDE.md §0.1, §0.2
and §5 and .claude/rules/application-protocol.md §13.1 through §13.3. Run
python3 scripts/writer_packet.py "${dossier}" --mode fold and read every part in one
message. Stop on a missing source. Read each file before editing it.
Apply only the résumé and structural findings below. Correct unsupported lines from
their source or restore the master line. Keep the map and resume/tailoring.md in
step with the résumé. Record each declined edit and the evidence for declining it.
For an unapproved reach item restore a supported version and put the proposal under
Open for you. Keep the prose report for the record. Leave prose files to the writer.
If the résumé changed, run weasyprint resume.html with the existing PDF basename
from the dossier's resume folder. Resolve the supplied PDF or the single PDF there.
Verify applied changes in the rendered files with pdftotext, or PyMuPDF if that is missing.
Get the local stamp from ${A.stamp ? JSON.stringify(A.stamp) :
    'python3 -c "from scripts.config import local_stamp; print(local_stamp())"'}.
Compute SHA-256 from the final bytes of ${dossier}/resume/resume.html.
Prepend a section to ${dossier}/resume/review-passes.md with this format:
## §13.1 review (<local stamp>, honesty review)
résumé sha256: <hex>
Record the verdict, checks, changes, cuts and declined edits with reasons.
Under Open for you list unresolved AMBER items and each "Cut for your yes:" line
verbatim. Check standing answers before listing a question. Keep earlier sections.
Run python3 scripts/fill_ready.py gates "${dossier}" --writing and then
python3 scripts/fill_ready.py gates "${dossier}". Fix only failures in your scope.
If the résumé changes again, re-render, verify and update the hash before the final
checks. Return complete=true only when the record is written, the fixes verified,
the final gates pass and no unresolved blocker remains. Report missing checks.
Review verdict: ${review.verdict}
Checks: ${review.checks}
Résumé and structure: ${JSON.stringify(structural)}
Prose report: ${JSON.stringify(proseFold)}
All reach items for the record: ${JSON.stringify(reachItems)}`, {
  label: `fold:${dossier.split('/').pop()}`,
  phase: 'Fold',
  agentType: 'dossier-writer',
  model: 'sonnet',
  effort: 'high',
  schema: {
    type: 'object',
    additionalProperties: false,
    required: ['complete', 'report'],
    properties: { complete: { type: 'boolean' }, report: text },
  },
})

const status = fold?.complete ? 'REVIEWED' : 'REVIEW FAILED'
log(`${dossier}: ${status}`)
return { ...result, status, proseFix: proseFold, fold }
