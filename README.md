# Competitor Intelligence Agent

<p align="center">
  <img src="https://img.shields.io/badge/version-1.0.0-blue.svg" alt="Version">
  <img src="https://img.shields.io/badge/license-MIT-green.svg" alt="License">
  <img src="https://img.shields.io/badge/node-20.x-brightgreen.svg" alt="Node.js">
  <img src="https://img.shields.io/badge/typescript-strict-yellow.svg" alt="TypeScript">
  <img src="https://img.shields.io/badge/MCP-Server-orange.svg" alt="MCP">
  <img src="https://img.shields.io/badge/LLM-OpenAI-purple.svg" alt="LLM">
</p>

<p align="center">
  <b>Automated Competitive Analysis and Market Intelligence</b><br>
  <i>Feature matrices, pricing analysis, strength/weakness profiling, and market positioning — delivered as structured intelligence briefs.</i>
</p>

---

## What It Does

Competitor Intelligence Agent is an MCP server that produces comprehensive competitive analysis briefs. Given competitor descriptions, it extracts features, analyzes pricing models, identifies strengths and weaknesses with sentiment scoring, determines market positioning, and builds a side-by-side competitive comparison matrix.

When no LLM API key is configured, a deterministic NLP engine analyzes the text and produces results using weighted keyword scoring.

### Core Capabilities

| Capability | Description |
|-----------|-------------|
| Feature Analysis | Categorizes features as core/advanced/basic, maps which competitors have each feature, rates importance |
| Pricing Analysis | Detects pricing models (per-seat, usage-based, tiered, freemium, enterprise), extracts price ranges |
| Strength/Weakness Profiling | Identifies positive and negative signals with sentiment scoring per competitor |
| Market Positioning | Determines target segment (enterprise, SMB, developer, consumer, agency), approach, and differentiators |
| Competitive Matrix | Side-by-side feature comparison across all analyzed competitors |
| Summary Generation | Produces a concise executive summary of the competitive landscape |
| Dual Mode | Deterministic keyword analysis + LLM-powered deep analysis |

---

## Architecture

```
┌──────────────────────────────────────────────────┐
│              MCP Client / Host                    │
└─────────────────────┬────────────────────────────┘
                      │ MCP Protocol
┌─────────────────────▼────────────────────────────┐
│        Competitor Intelligence Agent              │
│                                                   │
│  ┌───────────────────┐                            │
│  │  research_        │                            │
│  │  competitor       │                            │
│  └─────────┬─────────┘                            │
│            │                                      │
│  ┌─────────▼──────────────────────────────┐       │
│  │  Competitor Parser                     │       │
│  │  (name, features, pricing, website)    │       │
│  └─────────┬──────────────────────────────┘       │
│            │                                      │
│  ┌─────────▼──────────────────────────────┐       │
│  │  Analysis Engines                      │       │
│  │  + Feature Matrix                      │       │
│  │  + Pricing Analyzer                    │       │
│  │  + Strength/Weakness Profiler          │       │
│  │  + Positioning Analyzer                │       │
│  └─────────┬──────────────────────────────┘       │
│            │                                      │
│  ┌─────────▼──────────────────────────────┐       │
│  │  Competitive Matrix + Summary          │       │
│  └────────────────────────────────────────┘       │
└──────────────────────────────────────────────────┘
```

---

## Quick Start

### Prerequisites

- Node.js 18+
- npm

### Installation

```bash
git clone https://github.com/your-org/competitor-intelligence-agent.git
cd competitor-intelligence-agent
npm install
cp .env.example .env
```

### Run the Server

```bash
npm run build
npm start
```

SSE endpoint: `http://localhost:8080/sse`

---

## MCP Tool

### `research_competitor`

Produce a competitive intelligence brief for a company.

**Input:**

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `company` | string | Yes | Competitor name |
| `website` | string | No | Competitor website URL |
| `focus` | string | No | Analysis focus: `pricing`, `product`, or `gtm` |

**Output:**

```json
{
  "status": "completed",
  "method": "deterministic",
  "result": {
    "competitors_analyzed": 1,
    "feature_matrix": [
      {
        "feature": "api integration",
        "category": "core",
        "competitors_with": ["Competitor A"],
        "competitors_without": [],
        "importance": "high"
      }
    ],
    "pricing_analysis": [
      {
        "competitor": "Competitor A",
        "model": "tiered",
        "tiers": [],
        "signals": ["Pricing found: $29/mo, $99/mo", "Enterprise tier available"],
        "priceRange": { "min": 29, "max": 99, "currency": "USD" }
      }
    ],
    "strengths_weaknesses": [
      {
        "competitor": "Competitor A",
        "strengths": ["leading", "robust"],
        "weaknesses": ["expensive"],
        "overall_sentiment": "positive",
        "sentimentScore": 0.5
      }
    ],
    "positioning": [
      {
        "competitor": "Competitor A",
        "segment": "enterprise",
        "approach": "enterprise-focused",
        "target_audience": "large organizations and IT departments",
        "differentiator": "unique capability"
      }
    ],
    "competitive_matrix": [
      { "feature": "api integration", "Competitor A": true }
    ],
    "summary": "Analyzed 1 competitor: Competitor A. Core features: api integration. Pricing: tiered. Segment: enterprise."
  },
  "timestamp": "2026-08-15T10:30:00Z"
}
```

---

## Analysis Details

### Feature Categories

| Category | Criteria |
|----------|----------|
| Core | Present in 60%+ of competitors |
| Advanced | Present in 30-60% of competitors |
| Basic | Present in <30% of competitors |

### Feature Importance

| Level | Examples |
|-------|----------|
| High | API, integration, security, authentication, scalability, analytics, automation |
| Medium | Collaboration, customization, workflow, mobile, dashboard |
| Low | Theme, color, font, layout, notification |

### Pricing Models Detected

- Per-seat / per-user
- Usage-based / pay-as-you-go
- Flat-rate / fixed
- Freemium
- Tiered
- Enterprise / contact for quote

### Market Segments

- Enterprise, SMB, Developer, Consumer, Agency, Education

---

## Configuration

| Variable | Default | Description |
|----------|---------|-------------|
| `OPENAI_API_KEY` | -- | OpenAI API key (enables LLM mode) |
| `OPENAI_BASE_URL` | `https://api.openai.com/v1` | LLM API base URL |
| `OPENAI_MODEL` | `gpt-4o-mini` | Model name |
| `PORT` | `8080` | Server port |

---

## Testing

```bash
npm test
```

---

## Development

| Command | Description |
|---------|-------------|
| `npm run dev` | Start with watch mode (tsx) |
| `npm run build` | Compile TypeScript |
| `npm start` | Run compiled output |
| `npm test` | Run test suite |

---

## License

MIT
