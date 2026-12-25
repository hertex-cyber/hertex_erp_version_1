function normalizeHeader(value) {
  return String(value || '')
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '_')
    .replace(/^_+|_+$/g, '')
}

export function parseCsvRows(text) {
  const rows = []
  let row = []
  let value = ''
  let quoted = false
  const input = String(text || '').replace(/^\uFEFF/, '')
  for (let index = 0; index < input.length; index += 1) {
    const character = input[index]
    if (quoted) {
      if (character === '"' && input[index + 1] === '"') {
        value += '"'
        index += 1
      } else if (character === '"') {
        quoted = false
      } else {
        value += character
      }
      continue
    }
    if (character === '"') {
      quoted = true
    } else if (character === ',') {
      row.push(value.trim())
      value = ''
    } else if (character === '\n' || character === '\r') {
      if (character === '\r' && input[index + 1] === '\n') index += 1
      row.push(value.trim())
      value = ''
      if (row.some((cell) => cell !== '')) rows.push(row)
      row = []
    } else {
      value += character
    }
  }
  if (value !== '' || row.length) {
    row.push(value.trim())
    if (row.some((cell) => cell !== '')) rows.push(row)
  }
  return rows
}

export function parseCsvObjects(text) {
  const rows = parseCsvRows(text)
  if (!rows.length) {
    return { headers: [], rows: [], error: 'Paste CSV content or upload a file to continue.' }
  }
  const headers = rows[0].map(normalizeHeader)
  if (!headers.some(Boolean)) {
    return { headers: [], rows: [], error: 'The first row must contain column headers.' }
  }
  const dataRows = rows.slice(1)
  if (!dataRows.length) {
    return { headers, rows: [], error: 'No data rows found below the header.' }
  }
  const objects = dataRows.map((cells) => {
    const record = {}
    headers.forEach((header, index) => {
      const cell = cells[index]
      if (header && cell !== undefined && cell !== '') record[header] = cell
    })
    return record
  })
  return { headers, rows: objects, error: '' }
}
