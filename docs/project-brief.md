# Project brief

**Project name:** Universal AI Agentic Writing & Publishing Studio  
**Research blueprint:** AI Book Studio Research Blueprint  
**Source:** User-provided project initiation prompt in the Codex chat titled “universal-ai-agentic-writing-publishing-studio”.

## Vision

Build a commercial-grade product for researching, planning, writing, editing, illustrating, designing, typesetting, producing audiobooks, and publishing fiction and non-fiction books on web, Android, and iOS. Give users control over every book component, including structure, prose, visual assets, layout, typography, and output formats.

## Product modules

1. Fiction writing and non-fiction research/writing engines.
2. Multi-agent orchestration.
3. Topic, subtopic, and headline generation.
4. Hierarchical manuscript editing.
5. Image and illustration generation, scoped by topic and headline.
6. Book design templates and decorative divider/SVG ornament generation.
7. Typesetting and multi-format publishing.
8. Audiobook production.
9. Multilingual and Indic-language publishing.
10. Print-ready PDF production.
11. Quality assurance and publication certification.

## Platform and stack direction

- Web: Next.js, React, TypeScript.
- Android and iOS: React Native, TypeScript.
- Backend: Python, FastAPI, PostgreSQL.
- AI workflows: LangGraph and OpenAI APIs.
- Infrastructure: Docker, Redis, object storage, CI/CD.

Exact supported versions are checked before implementation and recorded in the architecture plan.

## Product invariants

- One canonical, versioned semantic manuscript model serves every client and output format.
- Every manuscript component has independent identity, edit history, style, approval/lock state, and selective regeneration controls.
- The user remains in control of content and publication decisions.
- AI outputs are reviewable and traceable.
- No phase is considered complete without implementation evidence and phase acceptance.

## Requested delivery sequence

P0 foundation and repository; P1 manuscript model; P2 identity and projects; P3 fiction engine; P4 non-fiction research/writing; P5 topic/headline studio; P6 orchestration; P7 advanced editor; P8 image generation; P9 design/dividers; P10 typesetting; P11 web; P12 Android; P13 iOS; P14 publishing; P15 audiobook; P16 multilingual/accessibility; P17 security, testing, and production deployment.

Complete one phase at a time. At each phase boundary, report functionality, files, architecture, data/API changes, test results, known issues, outstanding work, acceptance criteria, and next-phase requirements. Wait for explicit user approval before proceeding to the next phase.
