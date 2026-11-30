# CCIPA dashboard (frontend)

React 19 + TypeScript + Tailwind CSS 4 single-page app with 13 pages:

| Page | What it is for |
|---|---|
| Overview | Today's selection, review queue, complaints, expiring licences, upcoming uploads, safety switches |
| Discovery | Run scan / analyse / rights + select, browse source videos, start production, upload licensed media |
| Creators | Creator records and permission contacts |
| Sources | RSS / API / partner feeds, manual video registration, scan now |
| Licences | Create licences, upload evidence, verify / block / revoke |
| Rights checks | Audit trail of every rights decision; evaluate a use now |
| Complaints & takedowns | Log complaints, emergency takedown, uphold / reject |
| Content & review | Production status, run stages |
| (content detail) | Translation, key facts, scripts with fact-checks and references; approve / edit / reject; narration; previews |
| Videos & thumbnails | Play rendered shorts and long videos; download MP4, SRT, VTT, narration |
| Publishing queue | Scheduled uploads, attempts, errors, cancel / retry, run now |
| Channels & Pages | Connect YouTube / Facebook with OAuth, privacy defaults, public switch |
| Analytics & reports | Views, engagement, watch time, top videos; CSV and monthly reports |
| Users & audit log | User roles, password change, audit log |

## You do not need Node.js to use it

The built files are committed in `backend/app/web/` and FastAPI serves them at
`http://localhost:8000/app/`. Rebuild only when you change the frontend:

```bash
cd frontend
npm install
npm run build      # type-checks, then writes ../backend/app/web
npm run dev        # hot-reload dev server on :5173, proxying /api to :8000
```

The dashboard uses a strict Content-Security-Policy (no inline scripts or styles, no
third-party requests). Tokens live in `sessionStorage` and are cleared on sign-out.
