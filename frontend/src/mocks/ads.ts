/** In-memory stand-in for the ad-agent service. Resets on reload. */
import type { AdCategory, AdDraft, Decision, NewDraft } from '../api/ads'

const categories: AdCategory[] = [
  {
    id: 'all-products',
    direction: 'both',
    name: 'All products',
    products: [
      'The Planet',
      'The Container',
      'The Periodic Table',
      'Departures',
      'The Blockbuster',
      'The Barcode',
      'The Vending Machine',
      'The Chat',
      'The Passport',
      'The Keyboard',
      'Photo wall',
      'Import export split',
      'Everything',
      'Film strips',
      'Sea and air',
      'The index',
      'Postcards',
      'Honeycomb',
      'Shipping ticket',
      'The orbit',
    ],
    mode: 'both',
    handling_notes: 'Company-wide ad for all 29 categories and 101 products',
  },
  {
    id: 'import-crude-oil',
    direction: 'import',
    name: 'Crude oil and petroleum',
    products: ['Crude oil', 'LPG', 'LNG', 'Petroleum coke'],
    mode: 'sea',
    handling_notes: 'Bulk and hazardous; port-to-refinery',
  },
  {
    id: 'import-electronics',
    direction: 'import',
    name: 'Electronics and mobile phones',
    products: ['Mobile phone parts', 'Laptops', 'LED panels', 'Semiconductors'],
    mode: 'air',
    handling_notes: 'High value; careful packing and security',
  },
  {
    id: 'import-precious',
    direction: 'import',
    name: 'Gold, silver and precious stones',
    products: ['Gold bars', 'Silver', 'Rough diamonds', 'Pearls'],
    mode: 'air',
    handling_notes: 'High value; strict documents and insurance',
  },
  {
    id: 'import-coal',
    direction: 'import',
    name: 'Coal and coke',
    products: ['Thermal coal', 'Coking coal', 'Petcoke'],
    mode: 'sea',
    handling_notes: 'Bulk; dust and handling rules',
  },
  {
    id: 'import-machinery',
    direction: 'import',
    name: 'Machinery and capital goods',
    products: ['Industrial machines', 'Boilers', 'Pumps', 'Turbines'],
    mode: 'sea',
    handling_notes: 'Heavy or oversized; project cargo',
  },
  {
    id: 'import-chemicals-dyes',
    direction: 'import',
    name: 'Chemicals and dyes',
    products: ['Industrial chemicals', 'Solvents', 'Dyes', 'Resins'],
    mode: 'sea',
    handling_notes: 'Some are hazardous; safety papers needed',
  },
  {
    id: 'import-fertilizers',
    direction: 'import',
    name: 'Fertilizers',
    products: ['Urea', 'DAP', 'Potash'],
    mode: 'sea',
    handling_notes: 'Bulk or bagged; weather-sensitive',
  },
  {
    id: 'import-edible-oils',
    direction: 'import',
    name: 'Edible oils',
    products: ['Palm oil', 'Soybean oil', 'Sunflower oil'],
    mode: 'sea',
    handling_notes: 'Food grade; temperature control',
  },
  {
    id: 'import-metals',
    direction: 'import',
    name: 'Iron, steel and metals',
    products: ['Steel coils', 'Scrap', 'Aluminium', 'Copper'],
    mode: 'sea',
    handling_notes: 'Heavy; lashing and weight rules',
  },
  {
    id: 'import-pulses-dry-fruits',
    direction: 'import',
    name: 'Pulses and dry fruits',
    products: ['Lentils', 'Peas', 'Almonds', 'Cashew', 'Pistachios'],
    mode: 'sea',
    handling_notes: 'Food safety and phytosanitary checks',
  },
  {
    id: 'import-automobiles',
    direction: 'import',
    name: 'Automobiles and parts',
    products: ['Car parts', 'Tyres', 'Batteries', 'Two-wheeler parts'],
    mode: 'sea',
    handling_notes: 'Batteries can be hazardous',
  },
  {
    id: 'import-medical',
    direction: 'import',
    name: 'Medical devices and pharma inputs',
    products: ['Medical equipment', 'Active pharma ingredients'],
    mode: 'both',
    handling_notes: 'Regulatory approvals; some need cold chain',
  },
  {
    id: 'import-plastics-rubber',
    direction: 'import',
    name: 'Plastics and rubber',
    products: ['Polymers', 'Plastic granules', 'Rubber'],
    mode: 'sea',
    handling_notes: 'Bagged or palletised',
  },
  {
    id: 'import-paper-pulp',
    direction: 'import',
    name: 'Paper and pulp',
    products: ['Waste paper', 'Paper rolls', 'Wood pulp'],
    mode: 'sea',
    handling_notes: 'Keep dry; weight limits',
  },
  {
    id: 'export-petroleum',
    direction: 'export',
    name: 'Petroleum products',
    products: ['Diesel', 'Petrol', 'Jet fuel', 'Lubricants'],
    mode: 'sea',
    handling_notes: 'Hazardous; port permits needed',
  },
  {
    id: 'export-engineering',
    direction: 'export',
    name: 'Engineering goods',
    products: ['Pumps', 'Motors', 'Castings', 'Tools', 'Valves'],
    mode: 'sea',
    handling_notes: 'Heavy items; export documents',
  },
  {
    id: 'export-gems-jewellery',
    direction: 'export',
    name: 'Gems and jewellery',
    products: ['Cut diamonds', 'Gold jewellery', 'Silver jewellery'],
    mode: 'air',
    handling_notes: 'High value; insurance and secure transit',
  },
  {
    id: 'export-pharmaceuticals',
    direction: 'export',
    name: 'Pharmaceuticals',
    products: ['Generic medicines', 'Formulations', 'APIs'],
    mode: 'both',
    handling_notes: 'Regulatory papers; temperature rules for some',
  },
  {
    id: 'export-textiles',
    direction: 'export',
    name: 'Textiles and garments',
    products: ['Cotton yarn', 'Fabric', 'Shirts', 'Home textiles'],
    mode: 'both',
    handling_notes: 'Buyer deadlines; tracked closely',
  },
  {
    id: 'export-rice',
    direction: 'export',
    name: 'Rice',
    products: ['Basmati rice', 'Non-basmati rice'],
    mode: 'sea',
    handling_notes: 'Keep dry; quality and fumigation certificates',
  },
  {
    id: 'export-marine',
    direction: 'export',
    name: 'Marine products',
    products: ['Frozen shrimp', 'Fish', 'Squid'],
    mode: 'both',
    handling_notes: 'Cold chain must stay unbroken',
  },
  {
    id: 'export-spices-tea',
    direction: 'export',
    name: 'Spices and tea',
    products: ['Pepper', 'Cardamom', 'Chilli', 'Tea', 'Coffee'],
    mode: 'sea',
    handling_notes: 'Moisture-sensitive; hygiene certificates',
  },
  {
    id: 'export-leather-footwear',
    direction: 'export',
    name: 'Leather and footwear',
    products: ['Leather goods', 'Shoes', 'Bags', 'Leather garments'],
    mode: 'both',
    handling_notes: 'Tanning and chemical rules in some markets',
  },
  {
    id: 'export-auto-components',
    direction: 'export',
    name: 'Auto components',
    products: ['Brake parts', 'Engine parts', 'Wiring harnesses'],
    mode: 'both',
    handling_notes: 'Quality audits by buyers',
  },
  {
    id: 'export-electronics',
    direction: 'export',
    name: 'Electronics',
    products: ['Mobile phones', 'PCBs', 'Electronic assemblies'],
    mode: 'both',
    handling_notes: 'High value; export incentive papers',
  },
  {
    id: 'export-metals',
    direction: 'export',
    name: 'Iron, steel and aluminium',
    products: ['Steel products', 'Aluminium sheets', 'Aluminium ingots'],
    mode: 'sea',
    handling_notes: 'Heavy; weight and lashing rules',
  },
  {
    id: 'export-chemicals',
    direction: 'export',
    name: 'Chemicals',
    products: ['Organic chemicals', 'Inorganic chemicals', 'Pigments'],
    mode: 'sea',
    handling_notes: 'Some hazardous; safety datasheets',
  },
  {
    id: 'export-handicrafts',
    direction: 'export',
    name: 'Handicrafts and home decor',
    products: ['Wooden crafts', 'Brassware', 'Cane items'],
    mode: 'both',
    handling_notes: 'Fragile; packing and quality checks',
  },
  {
    id: 'export-plastics-packaging',
    direction: 'export',
    name: 'Plastics and packaging',
    products: ['Plastic bags', 'Containers', 'Packaging'],
    mode: 'sea',
    handling_notes: 'Bulk, light; check buyer rules',
  },
]

let drafts: AdDraft[] = []
let nextId = 1

export const mockAds = {
  categories: async () => categories,
  drafts: async () => [...drafts],
  create: async (body: NewDraft): Promise<AdDraft> => {
    const category = categories.find((c) => c.id === body.category_id)
    if (!category) throw new Error('Unknown category')
    const subject = category.direction === 'both' ? 'your goods' : (body.product ?? category.name)
    const verb = { import: 'Importing', export: 'Exporting', both: 'Importing or exporting' }[
      category.direction
    ]
    const freight = { air: 'Air', sea: 'Sea', both: 'Sea or air' }[category.mode]
    const draft: AdDraft = {
      ...body,
      id: nextId++,
      status: 'draft',
      copy_source: 'mock',
      content: {
        english: {
          primary_text: `${verb} ${subject}? Plan your shipment with CargoFlow.`,
          headline: `Move ${subject} with CargoFlow`,
          cta: 'WhatsApp us',
        },
        tamil: {
          primary_text: `${subject} சரக்கு அனுப்ப வேண்டுமா? CargoFlow உடன் திட்டமிடுங்கள்.`,
          headline: 'உங்கள் சரக்கு, CargoFlow உடன்',
          cta: 'WhatsApp',
        },
        hindi: {
          primary_text: `${subject} भेजना है? CargoFlow के साथ अपनी शिपमेंट प्लान करें।`,
          headline: 'आपका माल, CargoFlow के साथ',
          cta: 'WhatsApp करें',
        },
        image_brief: `${freight} freight handling of ${subject}, clean modern logistics setting.`,
      },
    }
    drafts = [draft, ...drafts]
    return draft
  },
  decide: async (id: number, action: Decision['action']): Promise<AdDraft> => {
    const draft = drafts.find((d) => d.id === id)
    if (!draft) throw new Error('Unknown draft')
    if (draft.status !== 'draft') throw new Error(`This draft is already ${draft.status}`)
    const decided: AdDraft = { ...draft, status: action === 'approve' ? 'approved' : 'rejected' }
    drafts = drafts.map((d) => (d.id === id ? decided : d))
    return decided
  },
}
