-- P4 stores web research, source records, evidence-linked drafts, and editorial reviews.
ALTER TABLE projects ADD CONSTRAINT projects_id_manuscript_unique UNIQUE (id, manuscript_id);
CREATE TABLE research_sources (
    id UUID PRIMARY KEY,
    project_id UUID NOT NULL REFERENCES projects(id) ON DELETE RESTRICT,
    url TEXT NOT NULL CHECK (url ~ '^https?://'),
    title VARCHAR(1000) NOT NULL CHECK (length(btrim(title)) > 0),
    authors JSONB NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(authors) = 'array'),
    publisher VARCHAR(500),
    published_on DATE,
    source_type TEXT NOT NULL CHECK (source_type IN ('web_page', 'book', 'journal', 'report', 'dataset', 'other')),
    locator VARCHAR(500),
    excerpt TEXT,
    notes TEXT,
    origin TEXT NOT NULL CHECK (origin IN ('manual', 'web_search')),
    status TEXT NOT NULL CHECK (status IN ('active', 'archived')),
    created_by UUID NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    UNIQUE (project_id, id),
    UNIQUE (project_id, url)
);

CREATE INDEX research_sources_project_title_idx ON research_sources (project_id, title);

CREATE TABLE research_runs (
    id UUID PRIMARY KEY,
    project_id UUID NOT NULL REFERENCES projects(id) ON DELETE RESTRICT,
    query TEXT NOT NULL CHECK (length(btrim(query)) >= 10),
    report TEXT NOT NULL CHECK (length(btrim(report)) > 0),
    model VARCHAR(120) NOT NULL,
    provider_response_id VARCHAR(200),
    created_by UUID NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    created_at TIMESTAMPTZ NOT NULL,
    UNIQUE (project_id, id)
);

CREATE INDEX research_runs_project_created_idx ON research_runs (project_id, created_at DESC);

CREATE TABLE research_run_citations (
    id UUID PRIMARY KEY,
    project_id UUID NOT NULL,
    run_id UUID NOT NULL,
    source_id UUID NOT NULL,
    ordinal INTEGER NOT NULL CHECK (ordinal > 0),
    start_index INTEGER NOT NULL CHECK (start_index >= 0),
    end_index INTEGER NOT NULL CHECK (end_index > start_index),
    UNIQUE (run_id, ordinal),
    FOREIGN KEY (project_id, run_id) REFERENCES research_runs(project_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (project_id, source_id) REFERENCES research_sources(project_id, id) ON DELETE RESTRICT
);

CREATE TABLE nonfiction_draft_series (
    id UUID PRIMARY KEY,
    project_id UUID NOT NULL REFERENCES projects(id) ON DELETE RESTRICT,
    manuscript_id UUID NOT NULL REFERENCES manuscripts(id) ON DELETE RESTRICT,
    title VARCHAR(500) NOT NULL CHECK (length(btrim(title)) > 0),
    manuscript_node_id UUID,
    created_by UUID NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    created_at TIMESTAMPTZ NOT NULL,
    UNIQUE (project_id, id),
    UNIQUE (project_id, id, manuscript_id),
    FOREIGN KEY (project_id, manuscript_id)
        REFERENCES projects(id, manuscript_id) ON DELETE RESTRICT,
    FOREIGN KEY (manuscript_id, manuscript_node_id)
        REFERENCES manuscript_nodes(manuscript_id, id) DEFERRABLE INITIALLY DEFERRED
);

CREATE TABLE nonfiction_drafts (
    id UUID PRIMARY KEY,
    project_id UUID NOT NULL,
    series_id UUID NOT NULL,
    version INTEGER NOT NULL CHECK (version > 0),
    brief TEXT NOT NULL CHECK (length(btrim(brief)) >= 20),
    research_run_id UUID,
    paragraphs JSONB NOT NULL CHECK (jsonb_typeof(paragraphs) = 'array' AND jsonb_array_length(paragraphs) > 0),
    body_sha256 CHAR(64) NOT NULL CHECK (body_sha256 ~ '^[a-f0-9]{64}$'),
    model VARCHAR(120) NOT NULL,
    provider_response_id VARCHAR(200),
    created_by UUID NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    created_at TIMESTAMPTZ NOT NULL,
    UNIQUE (series_id, version),
    UNIQUE (project_id, id),
    FOREIGN KEY (project_id, series_id) REFERENCES nonfiction_draft_series(project_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (project_id, research_run_id) REFERENCES research_runs(project_id, id) ON DELETE RESTRICT
);

CREATE INDEX nonfiction_drafts_series_version_idx ON nonfiction_drafts (series_id, version DESC);

CREATE TABLE nonfiction_draft_reviews (
    id UUID PRIMARY KEY,
    draft_id UUID NOT NULL UNIQUE REFERENCES nonfiction_drafts(id) ON DELETE RESTRICT,
    reviewer_id UUID NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    decision TEXT NOT NULL CHECK (decision IN ('approved', 'rejected')),
    comment TEXT CHECK (comment IS NULL OR length(comment) <= 2000),
    created_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE nonfiction_draft_paragraph_sources (
    draft_id UUID NOT NULL REFERENCES nonfiction_drafts(id) ON DELETE RESTRICT,
    paragraph_sequence INTEGER NOT NULL CHECK (paragraph_sequence > 0),
    project_id UUID NOT NULL,
    source_id UUID NOT NULL,
    PRIMARY KEY (draft_id, paragraph_sequence, source_id),
    FOREIGN KEY (project_id, draft_id) REFERENCES nonfiction_drafts(project_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (project_id, source_id) REFERENCES research_sources(project_id, id) ON DELETE RESTRICT
);

CREATE TABLE nonfiction_series_paragraphs (
    project_id UUID NOT NULL,
    series_id UUID NOT NULL,
    manuscript_id UUID NOT NULL,
    sequence INTEGER NOT NULL CHECK (sequence > 0),
    manuscript_node_id UUID NOT NULL UNIQUE,
    active BOOLEAN NOT NULL DEFAULT TRUE,
    PRIMARY KEY (series_id, sequence),
    UNIQUE (project_id, series_id, sequence),
    UNIQUE (project_id, series_id, sequence, manuscript_id),
    FOREIGN KEY (project_id, series_id, manuscript_id)
        REFERENCES nonfiction_draft_series(project_id, id, manuscript_id) ON DELETE RESTRICT,
    FOREIGN KEY (manuscript_id, manuscript_node_id)
        REFERENCES manuscript_nodes(manuscript_id, id) ON DELETE RESTRICT
);

CREATE TABLE nonfiction_series_citations (
    project_id UUID NOT NULL,
    series_id UUID NOT NULL,
    manuscript_id UUID NOT NULL,
    paragraph_sequence INTEGER NOT NULL,
    citation_sequence INTEGER NOT NULL CHECK (citation_sequence > 0),
    source_id UUID NOT NULL,
    manuscript_node_id UUID NOT NULL UNIQUE,
    active BOOLEAN NOT NULL DEFAULT TRUE,
    PRIMARY KEY (series_id, paragraph_sequence, citation_sequence),
    FOREIGN KEY (project_id, series_id, paragraph_sequence, manuscript_id)
        REFERENCES nonfiction_series_paragraphs(project_id, series_id, sequence, manuscript_id) ON DELETE RESTRICT,
    FOREIGN KEY (project_id, source_id) REFERENCES research_sources(project_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (manuscript_id, manuscript_node_id) REFERENCES manuscript_nodes(manuscript_id, id) ON DELETE RESTRICT
);
