import { chat, extractJSON, isConfigured } from "./llm.js";

interface CompetitorData {
  name: string;
  description: string;
  features: string[];
  pricing: string;
  website: string;
}

interface FeatureAnalysis {
  feature: string;
  category: "core" | "advanced" | "basic";
  competitors_with: string[];
  competitors_without: string[];
  importance: "high" | "medium" | "low";
}

interface PricingAnalysis {
  competitor: string;
  model: string;
  tiers: { name: string; price: string; features: string[] }[];
  signals: string[];
  priceRange: { min: number | null; max: number | null; currency: string } | null;
}

interface StrengthWeakness {
  competitor: string;
  strengths: string[];
  weaknesses: string[];
  overall_sentiment: "positive" | "neutral" | "negative";
  sentimentScore: number;
}

interface PositioningAnalysis {
  competitor: string;
  segment: string;
  approach: string;
  target_audience: string;
  differentiator: string;
}

interface IntelligenceResult {
  competitors_analyzed: number;
  feature_matrix: FeatureAnalysis[];
  pricing_analysis: PricingAnalysis[];
  strengths_weaknesses: StrengthWeakness[];
  positioning: PositioningAnalysis[];
  competitive_matrix: { feature: string; [competitor: string]: string | boolean }[];
  summary: string;
}

function validateInput(input: string): void {
  if (!input || typeof input !== "string") {
    throw new Error("Input must be a non-empty string describing competitors");
  }
  if (input.trim().length < 5) {
    throw new Error("Competitor description is too short");
  }
}

function parseCompetitors(input: string): CompetitorData[] {
  const competitorBlocks = input.split(/\n\s*\n/);
  const competitors: CompetitorData[] = [];

  for (const block of competitorBlocks) {
    const trimmed = block.trim();
    if (trimmed.length < 5) continue;

    const nameMatch = trimmed.match(/^(?:#{1,3}\s*)?(.+?)(?:\n|$)/);
    const name = nameMatch ? nameMatch[1].replace(/^#+\s*/, "").trim() : `Competitor ${competitors.length + 1}`;

    const websiteMatch = trimmed.match(/(?:website|url|site|web)\s*[:]\s*(https?:\/\/[^\s\n]+)/i);
    const website = websiteMatch ? websiteMatch[1] : "";

    const pricingMatch = trimmed.match(/(?:pricing|price|cost|plan|subscription)\s*[:]\s*(.+?)(?:\n\n|\n(?=[A-Z]))/is);
    const pricing = pricingMatch ? pricingMatch[1].trim() : "";

    const features: string[] = [];
    const featurePatterns = [
      /(?:features?|capabilities?|offers?|provides?|includes?)\s*[:]\s*(.+?)(?:\n\n|\n(?=[A-Z]))/is,
      /[-â€¢*]\s*(.+?)(?:\n|$)/gm,
    ];
    for (const p of featurePatterns) {
      let m;
      while ((m = p.exec(trimmed)) !== null) {
        const items = m[1].split(/[,;â€¢\n]/).map(s => s.trim()).filter(s => s.length > 2);
        features.push(...items);
      }
    }

    competitors.push({
      name,
      description: trimmed,
      features: [...new Set(features)].slice(0, 20),
      pricing,
      website,
    });
  }

  return competitors.length > 0 ? competitors : [{
    name: "Unknown Competitor",
    description: input,
    features: [],
    pricing: "",
    website: "",
  }];
}

function analyzeFeatures(competitors: CompetitorData[]): FeatureAnalysis[] {
  const allFeatures = new Map<string, Set<string>>();

  for (const comp of competitors) {
    for (const feature of comp.features) {
      const normalized = feature.toLowerCase().replace(/[^a-z0-9\s]/g, "").trim();
      if (normalized.length < 3) continue;

      if (!allFeatures.has(normalized)) {
        allFeatures.set(normalized, new Set());
      }
      allFeatures.get(normalized)!.add(comp.name);
    }
  }

  const featureAnalyses: FeatureAnalysis[] = [];
  for (const [feature, comps] of allFeatures) {
    const count = comps.size;
    const total = competitors.length;
    const ratio = count / Math.max(total, 1);

    let category: "core" | "advanced" | "basic";
    if (ratio >= 0.6) category = "core";
    else if (ratio >= 0.3) category = "advanced";
    else category = "basic";

    const importanceKeywords = {
      high: ["api", "integration", "security", "authentication", "scalability", "performance", "analytics", "automation", "reporting"],
      medium: ["collaboration", "customization", "workflow", "mobile", "dashboard", "export", "import"],
      low: ["theme", "color", "font", "layout", "notification", "badge", "avatar"],
    };

    let importance: "high" | "medium" | "low" = "medium";
    for (const [level, keywords] of Object.entries(importanceKeywords)) {
      if (keywords.some(k => feature.includes(k))) {
        importance = level as "high" | "medium" | "low";
        break;
      }
    }

    featureAnalyses.push({
      feature,
      category,
      competitors_with: [...comps],
      competitors_without: competitors.filter(c => !comps.has(c.name)).map(c => c.name),
      importance,
    });
  }

  featureAnalyses.sort((a, b) => {
    const catOrder = { core: 0, advanced: 1, basic: 2 };
    const impOrder = { high: 0, medium: 1, low: 2 };
    return catOrder[a.category] - catOrder[b.category] || impOrder[a.importance] - impOrder[b.importance] || b.competitors_with.length - a.competitors_with.length;
  });

  return featureAnalyses.slice(0, 30);
}

function analyzePricing(competitors: CompetitorData[]): PricingAnalysis[] {
  const results: PricingAnalysis[] = [];

  for (const comp of competitors) {
    const pricingText = comp.pricing || comp.description;
    const signals: string[] = [];
    const tiers: { name: string; price: string; features: string[] }[] = [];
    let priceRange: { min: number | null; max: number | null; currency: string } | null = null;

    const pricePatterns = [
      /\$([\d,]+(?:\.\d{2})?)(?:\s*\/\s*(?:mo|month|year|yr|annual|user|seat))?/gi,
      /â‚¬([\d,]+(?:\.\d{2})?)(?:\s*\/\s*(?:mo|month|year|yr|annual|user|seat))?/gi,
      /Â£([\d,]+(?:\.\d{2})?)(?:\s*\/\s*(?:mo|month|year|yr|annual|user|seat))?/gi,
    ];

    const prices: { amount: number; currency: string; raw: string }[] = [];
    for (const p of pricePatterns) {
      const currency = p.source.includes("$") ? "USD" : p.source.includes("â‚¬") ? "EUR" : "GBP";
      let m;
      while ((m = p.exec(pricingText)) !== null) {
        const amount = parseFloat(m[1].replace(/,/g, ""));
        if (!isNaN(amount) && amount > 0) {
          prices.push({ amount, currency, raw: m[0] });
        }
      }
    }

    if (prices.length > 0) {
      signals.push(`Pricing found: ${prices.map(p => p.raw).join(", ")}`);
      const amounts = prices.map(p => p.amount);
      priceRange = {
        min: Math.min(...amounts),
        max: Math.max(...amounts),
        currency: prices[0].currency,
      };
    }

    if (/\bfree\b/i.test(pricingText)) signals.push("Free tier or free trial mentioned");
    if (/\benterprise\b/i.test(pricingText)) signals.push("Enterprise tier available");
    if (/\bper\s*(?:user|seat|month)\b/i.test(pricingText)) signals.push("Per-user/per-seat pricing model");
    if (/\bflat\s*rate\b/i.test(pricingText) || /\bfixed\s*price\b/i.test(pricingText)) signals.push("Flat-rate pricing");
    if (/\busage[- ]based\b/i.test(pricingText) || /\bpay[- ]as[- ]you[- ]go\b/i.test(pricingText)) signals.push("Usage-based pricing");
    if (/\bfree\s*(?:trial|demo|plan)\b/i.test(pricingText)) signals.push("Free trial or demo available");
    if (/\bcontact\s*(?:us|sales)\b/i.test(pricingText) || /\bquote\b/i.test(pricingText)) signals.push("Contact for pricing (enterprise)");

    let model = "unknown";
    if (/\bper\s*(?:user|seat|month)\b/i.test(pricingText)) model = "per-seat";
    else if (/\busage[- ]based\b/i.test(pricingText) || /\bpay[- ]as[- ]you[- ]go\b/i.test(pricingText)) model = "usage-based";
    else if (/\bflat\s*rate\b/i.test(pricingText) || /\bfixed\b/i.test(pricingText)) model = "flat-rate";
    else if (/\bfree\b/i.test(pricingText) && !/\bfree\s*(?:trial|demo)\b/i.test(pricingText)) model = "freemium";
    else if (prices.length > 1) model = "tiered";
    else if (prices.length === 1) model = "single-tier";
    else if (/\benterprise\b/i.test(pricingText)) model = "enterprise/quote";

    const tierPatterns = [
      /(?:basic|starter|essential|free)\s*[:\-â€¢]?\s*(.+?)(?:\n|tier|plan)/gi,
      /(?:pro|professional|business)\s*[:\-â€¢]?\s*(.+?)(?:\n|tier|plan)/gi,
      /(?:enterprise|premium|business plus)\s*[:\-â€¢]?\s*(.+?)(?:\n|tier|plan)/gi,
    ];

    results.push({
      competitor: comp.name,
      model,
      tiers,
      signals,
      priceRange,
    });
  }

  return results;
}

function analyzeStrengthsWeaknesses(competitors: CompetitorData[]): StrengthWeakness[] {
  const results: StrengthWeakness[] = [];

  const positiveTerms: Record<string, number> = {
    leading: 2, best: 2.5, top: 2, excellent: 2.5, powerful: 2, robust: 2, scalable: 2,
    reliable: 2, fast: 1.5, intuitive: 2, user-friendly: 2, innovative: 2.5, trusted: 2,
    secure: 2, comprehensive: 2, flexible: 1.5, affordable: 1.5, popular: 1, award: 2,
    "market leader": 3, "industry standard": 2.5, "enterprise-grade": 2, "production-ready": 2,
    "real-time": 1.5, advanced: 2, seamless: 2, streamlined: 2, proven: 2, mature: 1.5,
    "open source": 2, community: 1.5, "free tier": 1.5, "easy to use": 2, "plug and play": 1.5,
  };

  const negativeTerms: Record<string, number> = {
    limited: -2, basic: -1, slow: -2, complex: -1.5, expensive: -2, pricey: -1.5, clunky: -2,
    outdated: -2, buggy: -2.5, unreliable: -2.5, poor: -2, difficult: -1.5, "steep learning": -2,
    lacking: -1.5, missing: -1, "no integration": -2, "small community": -1.5, "new startup": -1,
    unproven: -2, "security concerns": -2.5, downtime: -2.5, "limited support": -1.5, "no api": -2,
    "vendor lock-in": -2.5, proprietary: -1.5, closed: -1, niche: -1, "no mobile": -1.5,
    "no free tier": -1, "no trial": -1,
  };

  for (const comp of competitors) {
    const text = comp.description.toLowerCase();
    const strengths: string[] = [];
    const weaknesses: string[] = [];
    let posScore = 0;
    let negScore = 0;

    for (const [term, weight] of Object.entries(positiveTerms)) {
      if (text.includes(term)) {
        posScore += weight;
        strengths.push(term);
      }
    }
    for (const [term, weight] of Object.entries(negativeTerms)) {
      if (text.includes(term)) {
        negScore += Math.abs(weight);
        weaknesses.push(term);
      }
    }

    if (strengths.length === 0) strengths.push("No clear strengths identified from description");
    if (weaknesses.length === 0) weaknesses.push("No clear weaknesses identified from description");

    let sentiment: "positive" | "neutral" | "negative";
    if (posScore > negScore + 2) sentiment = "positive";
    else if (negScore > posScore + 2) sentiment = "negative";
    else sentiment = "neutral";

    const sentimentScore = Math.round(((posScore - negScore) / Math.max(posScore + negScore, 1)) * 100) / 100;

    results.push({
      competitor: comp.name,
      strengths: [...new Set(strengths)].slice(0, 5),
      weaknesses: [...new Set(weaknesses)].slice(0, 5),
      overall_sentiment: sentiment,
      sentimentScore,
    });
  }

  return results;
}

function analyzePositioning(competitors: CompetitorData[]): PositioningAnalysis[] {
  const results: PositioningAnalysis[] = [];

  const segmentKeywords: Record<string, string[]> = {
    enterprise: ["enterprise", "large business", "Fortune 500", "corporation", "org-wide", "team at scale", "multi-department", "compliance", "soc2", "gdpr"],
    smb: ["small business", "startup", "SMB", "growing company", "small team", "SME", "mid-market", "bootstrap"],
    developer: ["developer", "API", "SDK", "open source", "CLI", "GitHub", "technical", "integration", "code", "debug"],
    consumer: ["consumer", "personal", "individual", "free tier", "personal use", "everyday user", "consumer-grade"],
    agency: ["agency", "freelancer", "consultant", "client management", "white label", "reseller", "multi-client"],
    education: ["education", "student", "university", "school", "learning", "academic", "research"],
  };

  const approachKeywords: Record<string, string[]> = {
    "enterprise-focused": ["enterprise", "scalable", "compliance", "security", "sla", "audit", "governance"],
    "simplicity-driven": ["easy", "simple", "quick", "no-code", "no code", "drag", "drop", "minutes"],
    "developer-centric": ["API", "developer", "open source", "technical", "integration", "SDK", "CLI", "github"],
    "value-oriented": ["free", "affordable", "budget", "cost-effective", "cheap", "discount", "trial"],
    "feature-rich": ["advanced", "powerful", "robust", "full featured", "comprehensive", "complete"],
    "niche-focused": ["niche", "specialized", "industry-specific", "vertical", "tailored"],
  };

  for (const comp of competitors) {
    const text = comp.description.toLowerCase();

    const segmentScores: Record<string, number> = {};
    for (const [segment, keywords] of Object.entries(segmentKeywords)) {
      segmentScores[segment] = keywords.filter(k => text.includes(k)).length;
    }

    const topSegment = Object.entries(segmentScores).sort((a, b) => b[1] - a[1])[0];
    const segment = topSegment[1] > 0 ? topSegment[0] : "general";

    let approach = "undifferentiated";
    let approachScore = 0;
    for (const [approachType, keywords] of Object.entries(approachKeywords)) {
      const score = keywords.filter(k => text.includes(k)).length;
      if (score > approachScore) {
        approachScore = score;
        approach = approachType;
      }
    }

    let targetAudience = "general market";
    if (segment === "enterprise") targetAudience = "large organizations and IT departments";
    else if (segment === "smb") targetAudience = "small to medium businesses";
    else if (segment === "developer") targetAudience = "developers and technical teams";
    else if (segment === "consumer") targetAudience = "individual consumers";
    else if (segment === "agency") targetAudience = "agencies and freelancers";
    else if (segment === "education") targetAudience = "educational institutions";

    let differentiator = "No clear differentiator identified";
    const diffPatterns = [
      { pattern: /\b(only|first|unique|patent|proprietary|exclusive)\b/i, type: "unique capability" },
      { pattern: /\b(fastest|easiest|simplest|cheapest|most)\b/i, type: "market claim" },
      { pattern: /\b(open.?source|free|no.?code|ai.?powered|real.?time)\b/i, type: "technical differentiation" },
      { pattern: /\b(integration|api|plugin|extension|marketplace)\b/i, type: "ecosystem" },
    ];
    for (const { pattern, type } of diffPatterns) {
      if (pattern.test(text)) {
        differentiator = type;
        break;
      }
    }

    results.push({
      competitor: comp.name,
      segment,
      approach,
      target_audience: targetAudience,
      differentiator,
    });
  }

  return results;
}

function buildCompetitiveMatrix(competitors: CompetitorData[], featureMatrix: FeatureAnalysis[]): { feature: string; [competitor: string]: string | boolean }[] {
  const matrix: { feature: string; [competitor: string]: string | boolean }[] = [];

  for (const feature of featureMatrix.slice(0, 15)) {
    const row: { feature: string; [competitor: string]: string | boolean } = { feature: feature.feature };

    for (const comp of competitors) {
      row[comp.name] = feature.competitors_with.includes(comp.name);
    }

    matrix.push(row);
  }

  return matrix;
}

function generateSummary(
  competitors: CompetitorData[],
  featureMatrix: FeatureAnalysis[],
  pricingAnalysis: PricingAnalysis[],
  swAnalysis: StrengthWeakness[],
  positioning: PositioningAnalysis[]
): string {
  const parts: string[] = [];
  parts.push(`Analyzed ${competitors.length} competitor(s): ${competitors.map(c => c.name).join(", ")}`);

  const coreFeatures = featureMatrix.filter(f => f.category === "core");
  if (coreFeatures.length > 0) {
    parts.push(`Core features across market: ${coreFeatures.slice(0, 3).map(f => f.feature).join(", ")}`);
  }

  const pricingModels = pricingAnalysis.map(p => `${p.competitor}: ${p.model}`);
  if (pricingModels.length > 0) {
    parts.push(`Pricing approaches: ${pricingModels.join("; ")}`);
  }

  const posMap = new Map(positioning.map(p => [p.competitor, p.segment]));
  const segments = [...new Set(positioning.map(p => p.segment))];
  parts.push(`Market segments: ${segments.join(", ")}`);

  const differentiators = positioning.filter(p => p.differentiator !== "No clear differentiator identified");
  if (differentiators.length > 0) {
    parts.push(`Key differentiators: ${differentiators.map(d => `${d.competitor} (${d.differentiator})`).join("; ")}`);
  }

  return parts.join(". ") + ".";
}

function deterministicAnalyze(input: string): IntelligenceResult {
  const competitors = parseCompetitors(input);
  const featureMatrix = analyzeFeatures(competitors);
  const pricingAnalysis = analyzePricing(competitors);
  const strengthsWeaknesses = analyzeStrengthsWeaknesses(competitors);
  const positioning = analyzePositioning(competitors);
  const competitiveMatrix = buildCompetitiveMatrix(competitors, featureMatrix);
  const summary = generateSummary(competitors, featureMatrix, pricingAnalysis, strengthsWeaknesses, positioning);

  return {
    competitors_analyzed: competitors.length,
    feature_matrix: featureMatrix,
    pricing_analysis: pricingAnalysis,
    strengths_weaknesses: strengthsWeaknesses,
    positioning,
    competitive_matrix: competitiveMatrix,
    summary,
  };
}

export async function processItem(input: string, params: any = {}): Promise<any> {
  validateInput(input);
  if (!isConfigured()) {
    const result = deterministicAnalyze(input);
    return { status: "completed", input, result, method: "deterministic", timestamp: new Date().toISOString() };
  }
  const system = `You are a competitive intelligence analyst. Analyze the provided competitor information and produce a comprehensive competitive analysis. Return JSON with: competitors_analyzed (number), feature_matrix (array of {feature, category, competitors_with, competitors_without, importance}), pricing_analysis (array of {competitor, model, tiers, signals, priceRange}), strengths_weaknesses (array of {competitor, strengths, weaknesses, overall_sentiment, sentimentScore}), positioning (array of {competitor, segment, approach, target_audience, differentiator}), competitive_matrix (array of objects with feature and boolean per competitor), summary (string).`;
  const user = `Competitor Information:\n${input}\n\nAnalyze these competitors: extract features with importance levels, analyze pricing models and ranges, identify strengths/weaknesses with sentiment scores, determine market positioning and differentiators, and build a competitive comparison matrix.`;
  const result = await extractJSON<IntelligenceResult>(system, user);
  return { status: "completed", input, result, method: "llm", timestamp: new Date().toISOString() };
}
