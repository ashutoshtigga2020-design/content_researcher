---
trigger: glob
globs: "frontend/**/*.ts, frontend/**/*.tsx"
description: "React 18, TypeScript, Tailwind CSS, and Playwright E2E standards for ClipVault Review Studio."
---

# Frontend & E2E Coding Rules

1. **Strict TypeScript:** No `any` types in `src/api/client.ts` or component props. Mirror backend Pydantic schemas accurately.
2. **Testable Selectors:** Add explicit `data-testid` attributes to key interactive controls (topic input, launch button, filter tabs, filmstrip card, verify/reject buttons, screenshot upload input, export button, credits preview) so Playwright E2E tests are deterministic and flake-free.
3. **Resilient Media Rendering:** Every keyframe `<img>` must handle loading states and broken-image fallbacks cleanly.
4. **Keyboard Accessibility:** Review Studio shortcuts (`J`, `K`, `A`, `R`) must ignore keystrokes when focus is inside an `<input>`, `<textarea>`, or `<select>`.
5. **Build Gate:** Always verify changes with `npm run build` before finishing any frontend task.
