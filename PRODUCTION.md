# competitor-intelligence-agent

AI agent for competitor analysis and strategic insights

## Quick Start

```bash
npm install
cp .env.example .env
# Edit .env with your credentials
npm run dev
```

## Environment Variables

| Variable | Required |
|----------|----------|
| `OPENAI_API_KEY` | Required |

Copy `.env.example` to `.env` and fill in values.


## Tools

- **analyze_competitor** — Generate competitor analysis brief
- **track_changes** — Track competitor product changes

## Docker

```bash
docker build -t competitor-intelligence-agent .
docker run -p 8080:8080 --env-file .env competitor-intelligence-agent
```

## Health Check

```bash
curl http://localhost:8080/health
```

## API

Connect via MCP protocol:
- **SSE endpoint:** `http://localhost:8080/sse`
- **Message endpoint:** `http://localhost:8080/message`

## License

MIT
