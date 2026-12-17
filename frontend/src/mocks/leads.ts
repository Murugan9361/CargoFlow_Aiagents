/** Fictitious cargo-industry leads for Phase 1. Deterministic, so screens and tests are stable. */
import type { Lead, Message, ScoreBreakdownData, StageId, TimelineEntry } from '../api/types'
import { FACTORS } from '../api/types'

type Seed = [company: string, type: string, contact: string, tamil: boolean]

const CITIES: Record<string, Seed[]> = {
  Chennai: [
    ['முத்துநகர் சரக்கு சேவைகள்', 'Freight forwarder', 'செந்தில் முருகன்', true],
    ['Coromandel Freight Forwarders', 'Freight forwarder', 'Arvind Raghavan', false],
    ['Marina Customs House Agency', 'CHA', 'Meena Sundaram', false],
    ['காவேரி ஷிப்பிங் ஏஜென்சீஸ்', 'CHA', 'கவிதா செல்வம்', true],
    ['Ennore Container Lines', 'NVOCC', 'Joseph Antony', false],
    ['Sriperumbudur 3PL Warehousing', '3PL', 'Divya Krishnan', false],
    ['Adyar Consol Services', 'NVOCC', 'Karthik Subramani', false],
    ['பாண்டியன் லாஜிஸ்டிக்ஸ்', '3PL', 'பிரபு துரைசாமி', true],
    ['Royapuram Clearing Agents', 'CHA', 'Imran Basha', false],
    ['Madhavaram CFS Logistics', '3PL', 'Lakshmi Narayanan', false],
    ['Bay of Bengal Air Cargo', 'Freight forwarder', 'Suresh Babu', false],
    ['Guindy Export Forwarders', 'Freight forwarder', 'Anitha Rajan', false],
  ],
  Tuticorin: [
    ['தூத்துக்குடி கடல்வழி சரக்கு', 'Freight forwarder', 'இசக்கி ராஜா', true],
    ['Pearl City CHA Services', 'CHA', 'Xavier Fernando', false],
    ['VOC Port Shipping Agency', 'NVOCC', 'Murugesan Pillai', false],
    ['Gulf of Mannar Forwarders', 'Freight forwarder', 'Rani Jebaraj', false],
    ['திருச்செந்தூர் கிளியரிங் ஏஜென்சி', 'CHA', 'முத்துலட்சுமி', true],
    ['Harbour Road 3PL', '3PL', 'David Raj', false],
    ['Nellai Container Services', 'NVOCC', 'Sankara Narayanan', false],
    ['Thamirabarani Logistics', '3PL', 'Vignesh Kumar', false],
    ['Salt Coast Freight', 'Freight forwarder', 'Antony Roche', false],
    ['Vembar Clearing & Forwarding', 'CHA', 'Selvi Arumugam', false],
    ['Pandyan Consol Lines', 'NVOCC', 'Ganesh Perumal', false],
    ['New Port Cargo Movers', 'Freight forwarder', 'Fathima Beevi', false],
  ],
  Mumbai: [
    ['Ballard Estate Forwarders', 'Freight forwarder', 'Rohit Saxena', false],
    ['Sahar Air Cargo Agency', 'CHA', 'Neha Kulkarni', false],
    ['Konkan NVOCC Lines', 'NVOCC', 'Farhan Shaikh', false],
    ['Bhiwandi 3PL Partners', '3PL', 'Amit Deshmukh', false],
    ['Sewri Clearing House', 'CHA', 'Priya Nair', false],
    ['Western Ghats Freight', 'Freight forwarder', 'Sameer Joshi', false],
    ['Andheri Consol Services', 'NVOCC', 'Kavya Shetty', false],
    ['Thane Contract Logistics', '3PL', 'Rajesh Patil', false],
    ['Masjid Bunder CHA', 'CHA', 'Yusuf Merchant', false],
    ['Arabian Sea Forwarding', 'Freight forwarder', 'Sneha Iyer', false],
    ['Kurla Box Lines', 'NVOCC', 'Vikram Rao', false],
    ['Taloja Warehousing 3PL', '3PL', 'Pooja Gokhale', false],
  ],
  'Nhava Sheva': [
    ['JNPT Gateway Forwarders', 'Freight forwarder', 'Manish Thakur', false],
    ['Uran Customs Brokers', 'CHA', 'Deepak Mhatre', false],
    ['Sheva Container Lines', 'NVOCC', 'Irfan Qureshi', false],
    ['Dronagiri CFS Logistics', '3PL', 'Sunita Bhoir', false],
    ['Panvel Clearing Agents', 'CHA', 'Nitin Gharat', false],
    ['Elephanta Ocean Freight', 'Freight forwarder', 'Alisha D’Souza', false],
    ['Jasai Consol Services', 'NVOCC', 'Prakash Menon', false],
    ['Karanja Port Logistics', '3PL', 'Ashwin Koli', false],
    ['Belapur CHA Services', 'CHA', 'Ritu Sharma', false],
    ['Gavan Phata Forwarders', 'Freight forwarder', 'Omkar Naik', false],
    ['Dhutum NVOCC Services', 'NVOCC', 'Zoya Khan', false],
    ['Kalamboli Contract Logistics', '3PL', 'Harish Pawar', false],
  ],
}

const STAGE_CYCLE: StageId[] = [
  'research',
  'outreach',
  'whatsapp',
  'call',
  'qualified',
  'nurture',
  'long_nurture',
  'demo_booked',
  'closing',
  'qualified',
  'whatsapp',
  'nurture',
]

const TOTALS: Record<StageId, number | null> = {
  research: null,
  outreach: null,
  whatsapp: 52,
  call: 66,
  qualified: 78,
  nurture: 55,
  long_nurture: 31,
  demo_booked: 86,
  closing: 91,
}

const PAINS = [
  'Job files kept in Excel',
  'Job files split between Excel and Tally',
  'Billing delays after delivery order release',
  'No shipment tracking for FCL and LCL',
  'GST e-invoice effort at month end',
  'Detention and demurrage found too late',
]

const OWNERS: Record<string, string[]> = {
  Chennai: ['Arun Kumar', 'Divya Shankar'],
  Tuticorin: ['Divya Shankar', 'Arun Kumar'],
  Mumbai: ['Rahul Mehta', 'Sana Kapadia'],
  'Nhava Sheva': ['Sana Kapadia', 'Rahul Mehta'],
}

function scoreFor(total: number): ScoreBreakdownData {
  const out = {} as ScoreBreakdownData
  let used = 0
  FACTORS.forEach((f, i) => {
    const points = i === FACTORS.length - 1 ? total - used : Math.floor((total * f.max) / 100)
    out[f.id] = Math.min(f.max, points)
    used += out[f.id]
  })
  // Rounding can leave points over after the last factor is capped.
  for (const f of FACTORS) {
    const room = Math.min(f.max - out[f.id], total - used)
    out[f.id] += room
    used += room
  }
  return out
}

const BASE_TIME = Date.parse('2026-12-16T11:30:00Z') // 17:00 IST
const ago = (minutes: number) => new Date(BASE_TIME - minutes * 60_000).toISOString()

const REACH: Record<StageId, number> = {
  research: 0,
  outreach: 1,
  whatsapp: 2,
  call: 3,
  qualified: 4,
  nurture: 3,
  long_nurture: 2,
  demo_booked: 5,
  closing: 5,
}

export const reachedStep = (stage: StageId) => REACH[stage]

function conversations(reach: number, tamil: boolean, start: number) {
  const msg = (from: Message['from'], minutes: number, text: string): Message => ({
    from,
    text,
    at: ago(start - minutes),
  })
  return {
    email:
      reach >= 1
        ? [
            msg(
              'agent',
              60,
              'We work with forwarders and CHAs who track job files across Excel and Tally. Would a short walkthrough of CargoFlow be useful for your team?',
            ),
          ]
        : [],
    whatsapp:
      reach >= 2
        ? tamil
          ? [
              msg(
                'agent',
                120,
                'வணக்கம். நான் CargoFlow-வின் AI உதவியாளர். உங்கள் job file-களை இப்போது எப்படி நிர்வகிக்கிறீர்கள்?',
              ),
              msg('lead', 126, 'Excel மற்றும் Tally. Demurrage தாமதமாகத்தான் தெரிகிறது. விலை எவ்வளவு?'),
              msg('agent', 127, 'விலை குறித்து எங்கள் விற்பனை அதிகாரி உங்களுடன் பேசுவார்.'),
            ]
          : [
              msg(
                'agent',
                120,
                "Hello. I am CargoFlow's AI assistant. How do you manage your job files today?",
              ),
              msg(
                'lead',
                126,
                'Excel for the job file, Tally for billing. We find out about detention too late. What does it cost?',
              ),
              msg(
                'agent',
                127,
                'A salesperson will take you through pricing. May we call you to set that up?',
              ),
            ]
        : [],
    call:
      reach >= 3
        ? tamil
          ? [
              msg('agent', 200, 'வணக்கம், நான் CargoFlow AI உதவியாளர். நீங்கள் அழைக்கச் சொன்னதால் அழைக்கிறேன்.'),
              msg('lead', 201, 'ஆமாம். BL மற்றும் shipping bill விவரங்களை ஒரே இடத்தில் பார்க்க வேண்டும்.'),
            ]
          : [
              msg(
                'agent',
                200,
                "Hello, this is CargoFlow's AI assistant, calling because you asked for a call.",
              ),
              msg('lead', 201, 'Yes. We want HBL, shipping bill and e-invoice status in one place.'),
            ]
        : [],
  }
}

function timeline(reach: number, stage: StageId, start: number, owner: string | null) {
  const steps: [number, string, string][] = [
    [0, 'Research Agent', 'Account added with a verified decision maker'],
    [60, 'Outreach Agent', 'First email of the approved sequence sent'],
    [120, 'WhatsApp Agent', 'Lead messaged on WhatsApp; qualifying questions asked'],
    [200, 'Calling Agent', 'Callback completed at the lead’s request'],
    [230, 'Qualifier Agent', 'Lead scored against the six-factor scorecard'],
    [260, 'Handoff Agent', `Assigned to ${owner ?? 'a salesperson'} with a one-page brief`],
  ]
  const entries: TimelineEntry[] = steps
    .slice(0, reach + 1)
    .map(([minutes, agent, text]) => ({ at: ago(start - minutes), agent, text }))
  if (stage === 'nurture' || stage === 'long_nurture')
    entries.push({ at: ago(start - 240), agent: 'Nurture Agent', text: 'Enrolled for follow-up content' })
  if (stage === 'closing')
    entries.push({
      at: ago(start - 290),
      agent: 'Closing Agent',
      text: 'Proposal draft prepared for the salesperson',
    })
  return entries.reverse()
}

export function buildLeads(): Lead[] {
  const leads: Lead[] = []
  Object.entries(CITIES).forEach(([city, seeds], c) => {
    seeds.forEach(([company, type, name, tamil], i) => {
      const n = c * 12 + i
      const stage = STAGE_CYCLE[(i + c * 3) % STAGE_CYCLE.length]!
      const reach = REACH[stage]
      const base = TOTALS[stage]
      const total = base === null ? null : base + (n % 7)
      const owner = reach >= 5 || stage === 'qualified' ? OWNERS[city]![n % 2]! : null
      const start = 400 + n * 97
      const log = timeline(reach, stage, start, owner)
      leads.push({
        id: `00000000-0000-4000-8000-${String(n + 1).padStart(12, '0')}`,
        company,
        type,
        city,
        language: tamil || (city !== 'Mumbai' && city !== 'Nhava Sheva' && i % 3 === 0) ? 'Tamil' : 'English',
        contact: {
          name,
          role: ['Owner', 'Managing Director', 'CFO', 'Operations Head'][n % 4]!,
          phone: `+91 98••• ••${String(100 + n).slice(-3)}`,
          email: `contact${n + 1}@leads.example`,
        },
        stage,
        pipelineStage: stage,
        movedManually: false,
        score: total === null ? null : scoreFor(total),
        owner,
        pains: [PAINS[n % PAINS.length]!, PAINS[(n + 3) % PAINS.length]!],
        lastTouchAt: log[0]!.at,
        timeline: log,
        conversations: conversations(reach, tamil, start),
        consent:
          reach >= 2
            ? {
                status: 'opted_in',
                channel: 'WhatsApp',
                how: 'Messaged CargoFlow first',
                at: ago(start - 120),
              }
            : { status: 'not_recorded', channel: null, how: null, at: null },
      })
    })
  })
  return leads
}
