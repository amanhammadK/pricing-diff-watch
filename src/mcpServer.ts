import { Server } from "@modelcontextprotocol/sdk/server/index.js";
import { z } from "zod";
import { run } from "./agent.js";

export const server = new Server(
  { name: "competitor-intelligence-agent", version: "1.0.0" },
  { capabilities: { tools: {} } }
);

server.setRequestHandler("list_tools", async () => ({
  tools: [
    {
      name: "research_competitor",
      description: "Produce a competitive intelligence brief for a company",
      inputSchema: {
        type: "object",
        properties: {
          company: { type: "string", description: "Competitor name" },
          website: { type: "string", description: "Competitor website" },
          focus: { type: "string", description: "Aspect to focus on: pricing, product, gtm" },
        },
        required: ["company"],
      },
    },
  ],
}));

server.setRequestHandler("call_tool", async (request) => {
  const { name, arguments: args } = request.params;
  if (name === "research_competitor") {
    const result = await run(args);
    return { content: [{ type: "text", text: JSON.stringify(result, null, 2) }] };
  }
  throw new Error("Unknown tool");
});
