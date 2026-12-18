# Frontend color rules

Read `Frontend/lib/brand.ts` and `Frontend/app/globals.css` before styling UI. The AP mark and app icon share the brand value in `brand.ts`. Define semantic color roles and their light and dark variants only in `globals.css`, including Tailwind mappings.

- Use `bg-primary text-primary-foreground` for the main action, logo and selected controls. Use `ring-ring` for focus.
- Use `bg-secondary text-secondary-foreground` for supporting actions and quiet surfaces.
- Use `bg-tertiary text-tertiary-foreground` for subtle highlights, feedback panels and section headers.
- Keep most surfaces neutral with background, card, muted and border tokens. Prefer existing button variants. Keep destructive actions, status colors and charts separate from brand roles. Include text or an icon to convey status.
- Use semantic utilities or CSS variables in components. Avoid local hex, RGB, named colors, numbered palette classes and page-specific palette overrides. Add missing roles globally and migrate legacy colors when editing the relevant UI.
- Check light and dark themes, including hover, selected and keyboard focus. Aim for WCAG AA contrast of 4.5 to 1 for normal text and 3 to 1 for large text and essential control boundaries.
