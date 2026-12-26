# PROPVERSE AI — Property Manager Web Application

Standalone React + Vite + JavaScript + Tailwind CSS operations web application for PROPVERSE AI Property Managers managing multiple properties across different Property Owners.

## Run Locally

```bash
npm install
npm run dev
```

Open `http://localhost:5174` and click **Enter Demo Property Manager Portal** (runs alongside Property Owner on `http://localhost:5173`).

## Environment

- `VITE_API_BASE_URL=http://localhost:8000`
- `VITE_USE_MOCK_DATA=true` (isolated demo mode until shared FastAPI endpoints are ready)

## Scripts

- `npm run dev` — Start Vite dev server (port 5174)
- `npm test` — Run automated manager service & security boundary tests
- `npm run lint` — Run ESLint
- `npm run build` — Production build (`dist/`)
