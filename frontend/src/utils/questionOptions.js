/**
 * 从回答末尾解析「问题：… / 1. … / 2. …」为逐题可点击的选项。
 * 纯文本解析，不依赖模型输出特殊格式；解析不出多选项时返回 null，界面不显示选项条。
 */

function cleanLabel(raw) {
  let s = String(raw || '')
    .replace(/\*\*/g, '')
    .replace(/`/g, '')
    .replace(/^\s*[,，、:：\s]+/, '')
    .trim()
  s = s.split(/[。！？!?]/)[0] || s
  return s.replace(/[,，、\s]+$/, '').trim()
}

function shortLabel(s, max = 26) {
  return s.length > max ? s.slice(0, max - 1) + '…' : s
}

function extractOptions(raw) {
  const s = String(raw || '').replace(/\*\*/g, '').replace(/`/g, '')
  const out = []

  // 1) A / B / C
  if (s.includes('/') || s.includes('／')) {
    for (const p of s.split(/\s*[/／]\s*/)) {
      const c = cleanLabel(p)
      if (c.length >= 2) out.push(c)
    }
    if (out.length >= 2) return out
  }

  // 2) A，还是 B
  if (s.includes('还是')) {
    for (const p of s.split(/\s*[,，]?\s*还是\s*/)) {
      const c = cleanLabel(p)
      if (c.length >= 2) out.push(c)
    }
    if (out.length >= 2) return out
  }

  // 3) 「通常 X；如果你要 Y，我可以…」对比式
  if (s.includes('；') || s.includes(';')) {
    const [a, ...rest] = s.split(/[;；]/)
    const b = rest.join('；')
    const m = b.match(/如果你要(.+?)(?:，|,|。|$)/) || b.match(/或者(.+?)(?:，|,|。|$)/)
    const c1 = cleanLabel(a)
    const c2 = m ? cleanLabel(m[1]) : cleanLabel(b)
    if (c1.length >= 2 && c2.length >= 2) return [c1, c2]
  }

  return []
}

function stripQuestionPrefix(label, title) {
  const i = label.indexOf('——')
  if (i > 0 && title.startsWith(label.slice(0, i))) return label.slice(i + 2).trim()
  return label
}

/** 解析「方案 A（推荐）：… / 方案 B：…」这类方案对比，作为输入框上方的可点击选项 */
function parsePlanOptions(content) {
  const lines = String(content || '').replace(/\r\n?/g, '\n').split('\n')
  const clean = (s) => String(s || '').replace(/\*\*/g, '').replace(/`/g, '').trim()
  const planRe = /^\s*方案\s*([A-Za-z一二三四1-4])\s*(?:[（(]([^）)]*)[）)])?\s*[:：]\s*(.+)$/
  const items = []
  for (let i = 0; i < lines.length; i++) {
    const m = lines[i].trim().match(planRe)
    if (!m) continue
    const tag = `方案 ${m[1].toUpperCase()}`
    const note = m[2] ? `（${m[2].trim()}）` : ''
    const head = clean(m[3])
    const label = `${tag}${note}：${head}`
    items.push({
      label,
      short: shortLabel(`${tag}${note} · ${head}`, 26),
      recommended: /推荐|建议/.test(note)
    })
  }
  if (items.length < 2) return null
  const firstIdx = lines.findIndex((l) => planRe.test(l.trim()))
  const before = lines.slice(Math.max(0, firstIdx - 3), firstIdx).map(clean).filter(Boolean)
  const intro = before.length ? before[before.length - 1] : '请选择方案'
  let title = '你希望选哪种方案？'
  for (let i = lines.length - 1; i > firstIdx; i--) {
    const t = clean(lines[i])
    if (/希望选哪种|想选哪种|选哪种(方式|方案)?|选择哪种|希望用哪种|你觉得哪种/.test(t)) {
      const clauses = t.split(/(?<=[。！？!?])/)
      title = (clauses.find((c) => /希望选哪种|想选哪种|选哪种|选择哪种|希望用哪种|你觉得哪种/.test(c)) || t).trim()
      break
    }
  }
  const rec = items.find((x) => x.recommended)
  return {
    intro,
    questions: [{ id: 'plan', title, options: items.map(({ label, short }) => ({ label, short, value: label })) }],
    defaultChoice: rec ? rec.label : ''
  }
}

export function parseQuestionOptions(content) {
  const numbered = parseNumberedOptions(content)
  if (numbered) return numbered
  return parsePlanOptions(content)
}

function parseNumberedOptions(content) {
  const text = String(content || '').replace(/\r\n?/g, '\n')
  const lines = text.split('\n')
  let start = -1
  for (let i = 0; i < lines.length; i++) {
    if (/^\s*(?:问题|请确认|需要确认|确认一下)\s*[:：]/.test(lines[i])) {
      start = i
      break
    }
  }
  if (start < 0) return null

  const intro = lines[start].replace(/^\s*(?:问题|请确认|需要确认|确认一下)\s*[:：]\s*/, '').trim()
  const questions = []
  for (let i = start + 1; i < lines.length; i++) {
    const line = lines[i].trim()
    if (!line) {
      if (questions.length) break
      continue
    }
    const m = line.match(/^(\d+)\s*[.、)）]\s*(.+)$/)
    if (!m) break
    const body = m[2].trim()
    const options = extractOptions(body)
    if (options.length >= 2) {
      const title = cleanLabel(body.split(/[。？?]/)[0]) || body.slice(0, 40)
      const list = options.map((rawLabel) => {
        const label = stripQuestionPrefix(rawLabel, title) || rawLabel
        return { label, short: shortLabel(label), value: label }
      })
      questions.push({ id: m[1], title, options: list })
    }
  }
  if (!questions.length) return null

  let defaultChoice = ''
  const tail = lines.slice(start, Math.min(lines.length, start + 14)).join('\n')
  const dm =
    tail.match(/如果你没特别偏好[，,]?\s*我按(.+?)(?:来写|直接给你|，)/) ||
    tail.match(/我按\*\*(.+?)\*\*/) ||
    tail.match(/默认(?:方案|按)[：:]\s*(.+?)(?:\n|$)/)
  if (dm) defaultChoice = cleanLabel(dm[1])

  return { intro, questions, defaultChoice }
}
