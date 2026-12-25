export const PHONE_PATTERN = /^\+?[1-9]\d{6,14}$/

export const AGENT_VOICES = ['default', 'Kore', 'Puck', 'Charon', 'Fenrir', 'Aoede', 'Leda', 'Orus', 'Zephyr']

export function emptyAgentConfig() {
  return {
    business_name: '',
    identity_disclosure: '',
    primary_language: 'en',
    languages: ['en'],
    voice: 'default',
    speech_settings: {},
    system_instructions: '',
    personality: 'professional',
    calling_objective: '',
    questions: [],
    required_data_fields: [],
    branches: [],
    knowledge_base: [],
    objection_handling: [],
    human_handoff: {
      enabled: false,
      triggers: [],
      destination_phone: null,
      message: '',
    },
    max_call_duration_seconds: 180,
    silence_timeout_seconds: 8,
    interruption_enabled: true,
    recording: {
      enabled: false,
      consent_message: '',
      retention_days: null,
    },
    compliance: {
      consent_required: true,
      allowed_countries: [],
      calling_hours_start: '09:00',
      calling_hours_end: '20:00',
      timezone: 'Asia/Kolkata',
      suppress_optouts: true,
      recording_notice: '',
    },
    test_call: {
      enabled: true,
      destination_phone: null,
      dry_run_default: true,
      max_duration_seconds: 60,
    },
  }
}

export function normalizeAgentConfig(config = {}) {
  const defaults = emptyAgentConfig()
  return {
    ...defaults,
    ...config,
    languages: Array.isArray(config.languages) ? config.languages : defaults.languages,
    questions: Array.isArray(config.questions) ? config.questions : [],
    required_data_fields: Array.isArray(config.required_data_fields)
      ? config.required_data_fields
      : [],
    branches: Array.isArray(config.branches) ? config.branches : [],
    knowledge_base: Array.isArray(config.knowledge_base) ? config.knowledge_base : [],
    objection_handling: Array.isArray(config.objection_handling)
      ? config.objection_handling
      : [],
    human_handoff: { ...defaults.human_handoff, ...(config.human_handoff || {}) },
    recording: { ...defaults.recording, ...(config.recording || {}) },
    compliance: { ...defaults.compliance, ...(config.compliance || {}) },
    test_call: { ...defaults.test_call, ...(config.test_call || {}) },
  }
}

const WORKFLOW_TEMPLATE_SPECS = [
  {
    id: 'lead_qualification',
    label: 'Lead qualification',
    description: 'Confirm identity, understand the requirement, identify intent, and collect next steps.',
    introduction: 'Hello, this is the AI assistant calling from {business_name}. This call is handled by an AI assistant. Is now a good time to talk?',
    firstQuestion: 'Could you tell me what product or service you are looking for?',
    intentQuestion: 'Are you looking to make a purchase in the next 30 days?',
  },
  {
    id: 'product_enquiry',
    label: 'Product enquiry',
    description: 'Understand product requirements and connect the customer with sales.',
    introduction: 'Hello, this is the AI assistant from {business_name}. I am calling about your product enquiry.',
    firstQuestion: 'Which product are you interested in, and what quantity do you need?',
    intentQuestion: 'Would you like our sales team to prepare a quotation for you?',
  },
  {
    id: 'customer_feedback',
    label: 'Customer feedback',
    description: 'Collect feedback about a recent purchase or service experience.',
    introduction: 'Hello, this is the AI assistant from {business_name}. We are collecting feedback about your recent experience.',
    firstQuestion: 'How satisfied were you with our product or service?',
    intentQuestion: 'Do you have any complaint or suggestion you would like us to follow up on?',
  },
  {
    id: 'csat_nps',
    label: 'CSAT / NPS',
    description: 'Measure customer satisfaction and likelihood to recommend.',
    introduction: 'Hello, this is the AI assistant from {business_name}. We would like to ask two quick satisfaction questions.',
    firstQuestion: 'On a scale of one to ten, how likely are you to recommend us to a friend or colleague?',
    intentQuestion: 'What is the main reason for your score?',
  },
  {
    id: 'appointment_confirmation',
    label: 'Appointment confirmation',
    description: 'Confirm an appointment and handle rescheduling requests.',
    introduction: 'Hello, this is the AI assistant from {business_name}. I am calling to confirm your upcoming appointment.',
    firstQuestion: 'Will you be able to attend the appointment as scheduled?',
    intentQuestion: 'If not, what date and time would work better for you?',
  },
  {
    id: 'renewal_reminder',
    label: 'Renewal reminder',
    description: 'Remind customers about an upcoming renewal and identify questions.',
    introduction: 'Hello, this is the AI assistant from {business_name}. I am calling with a reminder about your upcoming renewal.',
    firstQuestion: 'Have you had a chance to review your renewal details?',
    intentQuestion: 'Would you like our team to contact you to complete the renewal?',
  },
  {
    id: 'delivery_feedback',
    label: 'Delivery feedback',
    description: 'Check delivery experience and capture any issues.',
    introduction: 'Hello, this is the AI assistant from {business_name}. We are following up on your recent delivery.',
    firstQuestion: 'Did your order arrive on time and in good condition?',
    intentQuestion: 'Is there anything about the delivery you would like us to resolve?',
  },
  {
    id: 'installation_feedback',
    label: 'Installation feedback',
    description: 'Evaluate installation service quality and follow-up needs.',
    introduction: 'Hello, this is the AI assistant from {business_name}. We are following up on your recent installation.',
    firstQuestion: 'Was the installation completed to your satisfaction?',
    intentQuestion: 'Would you like technical support to contact you about any issue?',
  },
  {
    id: 'support_followup',
    label: 'Support follow-up',
    description: 'Check whether a support issue was resolved.',
    introduction: 'Hello, this is the AI assistant from {business_name}. I am calling to follow up on your support request.',
    firstQuestion: 'Has your support issue been resolved?',
    intentQuestion: 'Would you like us to reopen or escalate the support request?',
  },
  {
    id: 'booking_confirmation',
    label: 'Booking confirmation',
    description: 'Confirm a booking and capture any change requests.',
    introduction: 'Hello, this is the AI assistant from {business_name}. I am calling to confirm your booking.',
    firstQuestion: 'Are the booking details still correct for you?',
    intentQuestion: 'Would you like to change the date, time, or number of people?',
  },
]

export const WORKFLOW_TEMPLATES = WORKFLOW_TEMPLATE_SPECS.map(({ id, label, description }) => ({
  id,
  label,
  description,
}))

export function buildWorkflowTemplate(templateId, businessName = '') {
  const spec = WORKFLOW_TEMPLATE_SPECS.find((item) => item.id === templateId) || WORKFLOW_TEMPLATE_SPECS[0]
  const intro = spec.introduction.replaceAll('{business_name}', businessName.trim() || 'our business')
  return {
    template_id: spec.id,
    name: spec.label,
    description: spec.description,
    config: {
      start_step: 'introduction',
      fallback_step: 'callback',
      variables: {},
      steps: [
        { key: 'introduction', type: 'message', text: intro, next_step: 'confirm', branches: [] },
        {
          key: 'confirm',
          type: 'question',
          text: 'Am I speaking with the right person?',
          next_step: 'primary_question',
          branches: [
            { field: 'right_person', operator: 'equals', value: 'no', next_step: 'callback' },
          ],
        },
        {
          key: 'primary_question',
          type: 'question',
          text: spec.firstQuestion,
          next_step: 'intent_question',
          branches: [],
        },
        {
          key: 'intent_question',
          type: 'question',
          text: spec.intentQuestion,
          next_step: 'closing',
          branches: [
            { field: 'needs_follow_up', operator: 'equals', value: 'yes', next_step: 'callback' },
          ],
        },
        {
          key: 'callback',
          type: 'message',
          text: 'Thank you. Our team will follow up with you shortly.',
          next_step: 'closing',
        },
        {
          key: 'closing',
          type: 'end',
          text: 'Thank you for your time. Goodbye.',
          branches: [],
        },
      ],
    },
  }
}

function parseCsvRows(text) {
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

const HEADER_ALIASES = {
  phone: 'phone',
  mobile: 'phone',
  phone_number: 'phone',
  number: 'phone',
  whatsapp: 'phone',
  full_name: 'full_name',
  name: 'full_name',
  contact_name: 'full_name',
  customer_name: 'full_name',
  email: 'email',
  company: 'company',
  timezone: 'timezone',
  language: 'language',
  consent_status: 'consent_status',
  consent: 'consent_status',
  consent_source: 'consent_source',
  consent_at: 'consent_at',
  source: 'source',
}

function normalizeHeader(value) {
  return String(value || '')
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '_')
    .replace(/^_+|_+$/g, '')
}

function normalizeConsent(value) {
  const clean = String(value || '').trim().toLowerCase()
  if (['consented', 'yes', 'true', 'y', '1', 'opt_in', 'opted_in'].includes(clean)) return 'consented'
  if (['revoked', 'no', 'false', 'n', '0', 'opted_out', 'opt_out'].includes(clean)) return 'revoked'
  return 'unknown'
}

export function parseContactsCsv(text, defaults = {}) {
  const rows = parseCsvRows(text)
  if (!rows.length) return { contacts: [], skipped: 0, errors: [] }
  const firstHeaders = rows[0].map(normalizeHeader)
  const mappedHeaders = firstHeaders.map((header) => HEADER_ALIASES[header] || null)
  const hasHeader = mappedHeaders.some(Boolean)
  const dataRows = hasHeader ? rows.slice(1) : rows
  let fallbackConsentAt = defaults.consent_at || null
  if (fallbackConsentAt) {
    const parsed = new Date(fallbackConsentAt)
    fallbackConsentAt = Number.isNaN(parsed.getTime()) ? null : parsed.toISOString()
  }
  const fallbackDefaults = {
    consent_status: defaults.consent_status || 'unknown',
    consent_source: defaults.consent_source || null,
    consent_at: fallbackConsentAt,
    source: defaults.source || 'csv_import',
    timezone: defaults.timezone || 'Asia/Kolkata',
    language: defaults.language || 'en',
  }
  const contacts = []
  const errors = []
  const seen = new Set()
  let skipped = 0
  dataRows.forEach((cells, index) => {
    const record = {}
    if (hasHeader) {
      mappedHeaders.forEach((field, column) => {
        if (field && cells[column] !== undefined) record[field] = cells[column]
      })
    } else {
      record.phone = cells[0] || ''
      record.full_name = cells[1] || ''
    }
    const phone = String(record.phone || '').replace(/[\s\-()]/g, '')
    if (!PHONE_PATTERN.test(phone)) {
      skipped += 1
      errors.push(`Row ${index + (hasHeader ? 2 : 1)}: invalid phone "${record.phone || ''}"`)
      return
    }
    if (seen.has(phone)) {
      skipped += 1
      errors.push(`Row ${index + (hasHeader ? 2 : 1)}: duplicate phone ${phone}`)
      return
    }
    seen.add(phone)
    let consentAt = record.consent_at || null
    if (consentAt) {
      const parsed = new Date(consentAt)
      consentAt = Number.isNaN(parsed.getTime()) ? null : parsed.toISOString()
    }
    const consentStatus = record.consent_status
      ? normalizeConsent(record.consent_status)
      : fallbackDefaults.consent_status
    contacts.push({
      full_name: String(record.full_name || '').trim().slice(0, 160),
      phone,
      email: record.email ? String(record.email).trim().slice(0, 255) : null,
      company: record.company ? String(record.company).trim().slice(0, 200) : null,
      timezone: record.timezone ? String(record.timezone).trim().slice(0, 64) : fallbackDefaults.timezone,
      language: record.language ? String(record.language).trim().slice(0, 16) : fallbackDefaults.language,
      consent_status: consentStatus,
      consent_source: record.consent_source || (consentStatus === 'consented' ? fallbackDefaults.consent_source : null),
      consent_at: consentAt || (consentStatus === 'consented' ? fallbackDefaults.consent_at : null),
      source: record.source || fallbackDefaults.source,
    })
  })
  return { contacts, skipped, errors }
}

export function formatDuration(seconds) {
  const total = Math.max(0, Math.round(Number(seconds) || 0))
  const minutes = Math.floor(total / 60)
  const remainder = total % 60
  if (minutes >= 60) {
    const hours = Math.floor(minutes / 60)
    return `${hours}h ${minutes % 60}m`
  }
  return minutes ? `${minutes}m ${remainder}s` : `${remainder}s`
}

export function formatDateTime(value) {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return '—'
  return date.toLocaleString('en-IN', {
    day: '2-digit',
    month: 'short',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
}

export function splitList(value) {
  return String(value || '')
    .split(/[\n,]+/)
    .map((item) => item.trim())
    .filter(Boolean)
}
