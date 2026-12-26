# DataSentinel

DataSentinel is a full-stack AI engineering project.

## Structure

```text
DataSentinel/
├── backend/          # FastAPI service, managed with uv
├── frontend/         # Next.js app (TypeScript, Tailwind CSS)
├── docs/             # Project documentation
├── compose.yaml      # Local PostgreSQL and Redis services
└── .env.example      # Root environment template
```

## Requirements

- Python 3.12+
- uv
- Node.js 20+ and npm
- Docker with Compose

## Setup

1. Copy the environment templates and fill in your values:
   - `.env.example` -> `.env`
   - `backend/.env.example` -> `backend/.env`
   - `frontend/.env.example` -> `frontend/.env.local`
2. Start local services: `docker compose up -d`
3. Install backend dependencies: `cd backend && uv sync`
4. Run the backend: `cd backend && uv run uvicorn app.main:app --reload`
5. Install frontend dependencies: `cd frontend && npm install`
6. Run the frontend: `cd frontend && npm run dev`
