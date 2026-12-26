# PROPVERSE AI — Property Owner Web Application

Enterprise Property Manager / House Owner web application for PROPVERSE AI, tailored for Dubai real estate portfolio maintenance, AI-triaged complaint review, repairs tracking, approvals, and property maintenance passports.

## Running Locally

```bash
npm install
cp .env.example .env
npm run dev
```

Open `http://localhost:5173`.

## Environment Configuration

- `VITE_API_BASE_URL=http://localhost:8000` — FastAPI backend base URL
- `VITE_USE_MOCK_DATA=true` — Enables isolated demo mode with sample Dubai real estate data when the backend is unavailable. Set to `false` once backend routes are live.

## Scripts

- `npm run dev` — Start Vite development server
- `npm run build` — Build production bundle (`dist/`)
- `npm run preview` — Preview production build locally
- `npm run lint` — Run ESLint checks
