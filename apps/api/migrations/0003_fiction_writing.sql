-- P3 reviewed fiction outlines, chapter drafts, and editorial decisions.
CREATE TABLE fiction_outlines (
    id UUID PRIMARY KEY,
    project_id UUID NOT NULL REFERENCES projects(id) ON DELETE RESTRICT,
    version INTEGER NOT NULL CHECK (version > 0),
    title VARCHAR(500) NOT NULL CHECK (length(btrim(title)) > 0),
    premise TEXT NOT NULL CHECK (length(btrim(premise)) > 0),
    brief TEXT NOT NULL CHECK (length(btrim(brief)) > 0),
    language VARCHAR(40) NOT NULL,
    model VARCHAR(120) NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('draft', 'approved', 'rejected', 'superseded')),
    created_by UUID NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    created_at TIMESTAMPTZ NOT NULL,
    UNIQUE (project_id, version)
);

CREATE INDEX fiction_outlines_project_version_idx
    ON fiction_outlines (project_id, version DESC);

CREATE TABLE fiction_outline_chapters (
    id UUID PRIMARY KEY,
    outline_id UUID NOT NULL REFERENCES fiction_outlines(id) ON DELETE RESTRICT,
    manuscript_id UUID NOT NULL REFERENCES manuscripts(id) ON DELETE RESTRICT,
    sequence INTEGER NOT NULL CHECK (sequence > 0),
    title VARCHAR(300) NOT NULL CHECK (length(btrim(title)) > 0),
    synopsis TEXT NOT NULL CHECK (length(btrim(synopsis)) > 0),
    viewpoint VARCHAR(200) NOT NULL,
    setting VARCHAR(500) NOT NULL,
    emotional_beat VARCHAR(500) NOT NULL,
    target_word_count INTEGER NOT NULL CHECK (target_word_count BETWEEN 250 AND 5000),
    manuscript_node_id UUID UNIQUE,
    UNIQUE (id, manuscript_id),
    FOREIGN KEY (manuscript_id, manuscript_node_id)
        REFERENCES manuscript_nodes(manuscript_id, id) ON DELETE RESTRICT,
    UNIQUE (outline_id, sequence)
);

CREATE TABLE fiction_outline_reviews (
    id UUID PRIMARY KEY,
    outline_id UUID NOT NULL UNIQUE REFERENCES fiction_outlines(id) ON DELETE RESTRICT,
    reviewer_id UUID NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    decision TEXT NOT NULL CHECK (decision IN ('approved', 'rejected')),
    comment TEXT CHECK (comment IS NULL OR length(comment) <= 2000),
    created_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE fiction_chapter_drafts (
    id UUID PRIMARY KEY,
    outline_chapter_id UUID NOT NULL REFERENCES fiction_outline_chapters(id) ON DELETE RESTRICT,
    version INTEGER NOT NULL CHECK (version > 0),
    paragraphs JSONB NOT NULL CHECK (jsonb_typeof(paragraphs) = 'array' AND jsonb_array_length(paragraphs) > 0),
    body_sha256 CHAR(64) NOT NULL CHECK (body_sha256 ~ '^[a-f0-9]{64}$'),
    model VARCHAR(120) NOT NULL,
    provider_response_id VARCHAR(200),
    created_by UUID NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    created_at TIMESTAMPTZ NOT NULL,
    UNIQUE (outline_chapter_id, version)
);

CREATE INDEX fiction_chapter_drafts_history_idx
    ON fiction_chapter_drafts (outline_chapter_id, version DESC);

CREATE TABLE fiction_chapter_reviews (
    id UUID PRIMARY KEY,
    draft_id UUID NOT NULL UNIQUE REFERENCES fiction_chapter_drafts(id) ON DELETE RESTRICT,
    reviewer_id UUID NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    decision TEXT NOT NULL CHECK (decision IN ('approved', 'rejected')),
    comment TEXT CHECK (comment IS NULL OR length(comment) <= 2000),
    created_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE fiction_chapter_paragraphs (
    outline_chapter_id UUID NOT NULL REFERENCES fiction_outline_chapters(id) ON DELETE RESTRICT,
    manuscript_id UUID NOT NULL REFERENCES manuscripts(id) ON DELETE RESTRICT,
    sequence INTEGER NOT NULL CHECK (sequence > 0),
    manuscript_node_id UUID NOT NULL UNIQUE,
    active BOOLEAN NOT NULL DEFAULT TRUE,
    PRIMARY KEY (outline_chapter_id, sequence),
    FOREIGN KEY (outline_chapter_id, manuscript_id)
        REFERENCES fiction_outline_chapters(id, manuscript_id) ON DELETE RESTRICT,
    FOREIGN KEY (manuscript_id, manuscript_node_id)
        REFERENCES manuscript_nodes(manuscript_id, id) ON DELETE RESTRICT
);
