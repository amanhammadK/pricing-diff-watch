import { processItem } from "./core.js";

export interface CompetitorBrief {
  overview: string;
  strengths: string[];
  weaknesses: string[];
  pricing: string;
  recommendations: string[];
}

export async function research(company: string, website?: string, focus?: string): Promise<CompetitorBrief> {
  const input = company + (website ? `\nWebsite: ${website}` : "") + (focus ? `\nFocus: ${focus}` : "");
  const result = await processItem(input, { website, focus });
  return result.result as CompetitorBrief;
}

export async function run(args: any): Promise<any> {
  const input = [args.company, args.website ? `Website: ${args.website}` : "", args.focus ? `Focus: ${args.focus}` : ""].filter(Boolean).join("\n");
  const result = await processItem(input, { website: args.website, focus: args.focus });
  return { configured: true, ...result };
}
