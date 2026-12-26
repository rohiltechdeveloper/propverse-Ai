// Lightweight inline SVG artwork generators for property cards & maintenance evidence thumbnails.
// Ensures crisp visuals offline without relying on external stock URLs.

export function createPropertyArtworkDataUri({ title, accent = '#2563EB', variant = 'tower' }) {
  const shapes =
    variant === 'villa'
      ? `
        <rect x="65" y="96" width="270" height="72" rx="4" fill="#FFFFFF" fill-opacity="0.92"/>
        <polygon points="50,98 200,48 350,98" fill="#1E293B" fill-opacity="0.88"/>
        <rect x="110" y="114" width="44" height="54" rx="2" fill="${accent}" fill-opacity="0.22"/>
        <rect x="176" y="114" width="48" height="32" rx="2" fill="${accent}" fill-opacity="0.32"/>
        <rect x="246" y="114" width="44" height="32" rx="2" fill="${accent}" fill-opacity="0.22"/>
        <rect x="65" y="164" width="270" height="8" fill="#0EA5E9" fill-opacity="0.35"/>
      `
      : variant === 'townhouse'
        ? `
          <rect x="52" y="82" width="90" height="88" rx="3" fill="#FFFFFF" fill-opacity="0.92"/>
          <rect x="155" y="72" width="90" height="98" rx="3" fill="#FFFFFF" fill-opacity="0.96"/>
          <rect x="258" y="86" width="90" height="84" rx="3" fill="#FFFFFF" fill-opacity="0.9"/>
          <rect x="72" y="98" width="20" height="24" rx="2" fill="${accent}" fill-opacity="0.3"/>
          <rect x="102" y="98" width="20" height="24" rx="2" fill="${accent}" fill-opacity="0.22"/>
          <rect x="175" y="90" width="22" height="28" rx="2" fill="${accent}" fill-opacity="0.35"/>
          <rect x="206" y="90" width="22" height="28" rx="2" fill="${accent}" fill-opacity="0.25"/>
          <rect x="276" y="102" width="20" height="24" rx="2" fill="${accent}" fill-opacity="0.3"/>
        `
        : variant === 'commercial'
          ? `
            <rect x="92" y="38" width="112" height="136" rx="4" fill="#0F172A" fill-opacity="0.86"/>
            <rect x="212" y="62" width="96" height="112" rx="4" fill="#1E293B" fill-opacity="0.82"/>
            <g fill="#38BDF8" fill-opacity="0.45">
              <rect x="106" y="54" width="84" height="8" rx="1"/>
              <rect x="106" y="70" width="84" height="8" rx="1"/>
              <rect x="106" y="86" width="84" height="8" rx="1"/>
              <rect x="106" y="102" width="84" height="8" rx="1"/>
              <rect x="106" y="118" width="84" height="8" rx="1"/>
              <rect x="224" y="78" width="72" height="8" rx="1"/>
              <rect x="224" y="94" width="72" height="8" rx="1"/>
              <rect x="224" y="110" width="72" height="8" rx="1"/>
            </g>
          `
          : `
            <rect x="88" y="42" width="96" height="132" rx="4" fill="#FFFFFF" fill-opacity="0.93"/>
            <rect x="196" y="26" width="116" height="148" rx="4" fill="#FFFFFF" fill-opacity="0.97"/>
            <g fill="${accent}" fill-opacity="0.28">
              <rect x="104" y="58" width="18" height="14" rx="1"/>
              <rect x="130" y="58" width="18" height="14" rx="1"/>
              <rect x="156" y="58" width="14" height="14" rx="1"/>
              <rect x="104" y="82" width="18" height="14" rx="1"/>
              <rect x="130" y="82" width="18" height="14" rx="1"/>
              <rect x="104" y="106" width="18" height="14" rx="1"/>
              <rect x="130" y="106" width="18" height="14" rx="1"/>
              <rect x="214" y="44" width="22" height="16" rx="1"/>
              <rect x="244" y="44" width="22" height="16" rx="1"/>
              <rect x="274" y="44" width="22" height="16" rx="1"/>
              <rect x="214" y="70" width="22" height="16" rx="1"/>
              <rect x="244" y="70" width="22" height="16" rx="1"/>
              <rect x="274" y="70" width="22" height="16" rx="1"/>
              <rect x="214" y="96" width="22" height="16" rx="1"/>
              <rect x="244" y="96" width="22" height="16" rx="1"/>
              <rect x="274" y="96" width="22" height="16" rx="1"/>
            </g>
          `;

  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 190" role="img" aria-label="${title}">
    <defs>
      <linearGradient id="sky" x1="0" y1="0" x2="1" y2="1">
        <stop offset="0%" stop-color="#EFF6FF"/>
        <stop offset="55%" stop-color="#E2E8F0"/>
        <stop offset="100%" stop-color="#DBEAFE"/>
      </linearGradient>
    </defs>
    <rect width="400" height="190" fill="url(#sky)"/>
    <circle cx="330" cy="40" r="24" fill="${accent}" fill-opacity="0.14"/>
    ${shapes}
    <rect x="0" y="170" width="400" height="20" fill="#0F172A" fill-opacity="0.06"/>
  </svg>`;

  return `data:image/svg+xml;utf8,${encodeURIComponent(svg)}`;
}

export function createEvidenceArtworkDataUri({ label, badge, tone = '#2563EB' }) {
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 480 280" role="img" aria-label="${label}">
    <rect width="480" height="280" fill="#F1F5F9"/>
    <rect x="24" y="24" width="432" height="232" rx="10" fill="#FFFFFF" stroke="#CBD5E1" stroke-width="1.5"/>
    <rect x="44" y="44" width="128" height="24" rx="4" fill="${tone}" fill-opacity="0.14"/>
    <text x="56" y="60" font-family="Inter, Arial, sans-serif" font-size="11" font-weight="600" fill="${tone}">${badge}</text>
    <rect x="44" y="86" width="392" height="114" rx="8" fill="#F8FAFC" stroke="#E2E8F0" stroke-dasharray="5 4"/>
    <path d="M170 156 L212 118 L248 148 L276 126 L316 156 Z" fill="#94A3B8" fill-opacity="0.45"/>
    <circle cx="204" cy="112" r="10" fill="${tone}" fill-opacity="0.35"/>
    <text x="44" y="228" font-family="Inter, Arial, sans-serif" font-size="13" font-weight="600" fill="#0F172A">${label}</text>
    <text x="44" y="244" font-family="Inter, Arial, sans-serif" font-size="11" fill="#64748B">Maintenance inspection attachment</text>
  </svg>`;
  return `data:image/svg+xml;utf8,${encodeURIComponent(svg)}`;
}
