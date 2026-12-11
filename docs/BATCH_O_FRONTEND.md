# Batch O follow-up acceptance (118–130)

The original Batch O adds security audit, settlement evidence, workspace deletion, responsive navigation, session expiry, view error boundaries and contextual help. This follow-up fixes the release-blocking TypeScript null error, makes the global reload action distinct from local Retry, introduces a workspace setup guide, shared data loading/error/empty states across the major list screens, and bounded workflow-list rendering and visible-node canvas rendering. Keyboard-selectable workflow rows and automated axe WCAG audits supplement the existing mobile/tablet navigation tests.

Acceptance requires actual passing builds, browser matrix, accessibility findings resolved and human assistive-technology verification. Automated accessibility tree checks are not a substitute for a human using a screen reader. UI coverage for every sub-panel and high-volume actual backend datasets must still be reviewed; no claim of complete acceptance is made by this file.

The accessibility engineering work includes native focus-managed dialogs, keyboard focus restoration, a textual alternative for workflow graphs, and automated WCAG and accessibility-tree tests on the browser matrix. Real human screen-reader acceptance is recorded separately; it cannot be inferred from automated tests.


## Batch V visual acceptance (user-supplied design checklist)

Review each rendered screen at desktop and mobile sizes. Record actual findings with screenshots and source locations, not merely a passing source scan.

- Use a restrained, coherent palette and one primary action accent. No default purple gradients, neon decoration, aurora glows, gratuitous glass, or ornamental rainbow side borders.
- Use functional line icons, not emoji navigation or decorative status dots. Status must be explicit text, with color supplementary.
- Prefer flat lists, tables, dividers and whitespace over repeated or nested cards. Choose layout according to the founder's task, not a generic marketing template.
- Establish a consistent four-pixel spacing rhythm and alignment; readable type hierarchy and tabular figures. Use locally available typography; no paid or remote font dependency.
- Make the main action distinguishable; use secondary or text actions for alternatives. No decorative hover movement, abstract orbs, stock photos, or unnecessary animation.
- Use specific copy about recorded business data, council decisions and workflows. No generic marketing claims, invented testimonials, numbers or verification. Clearly label demo and unavailable data.
- Preserve accessibility, reduced motion, focus behavior, responsive navigation, all existing workflows and truthful financial provenance. Automated browser checks supplement, but do not replace, rendered visual and human accessibility review.

Initial implementation covers the shared style primitives, authentication shell and overview. Other screens still require individual visual review before Batch V can be accepted.
