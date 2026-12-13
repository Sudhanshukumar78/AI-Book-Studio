-- P1 canonical manuscript storage. User/workspace ownership is added in P2.
CREATE TABLE manuscripts (
    id UUID PRIMARY KEY,
    schema_version TEXT NOT NULL CHECK (schema_version = '1.0.0'),
    title TEXT NOT NULL CHECK (length(btrim(title)) > 0),
    subtitle TEXT,
    language TEXT NOT NULL,
    direction TEXT NOT NULL CHECK (direction IN ('ltr', 'rtl')),
    genre TEXT NOT NULL CHECK (genre IN ('fiction', 'nonfiction', 'other')),
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE manuscript_nodes (
    manuscript_id UUID NOT NULL REFERENCES manuscripts(id) ON DELETE RESTRICT,
    id UUID NOT NULL,
    parent_id UUID,
    kind TEXT NOT NULL CHECK (kind IN (
        'part', 'chapter', 'section', 'heading', 'paragraph', 'blockquote',
        'list', 'table', 'figure', 'caption', 'citation', 'divider'
    )),
    order_index INTEGER NOT NULL CHECK (order_index >= 0),
    lifecycle TEXT NOT NULL CHECK (lifecycle IN ('draft', 'in_review', 'approved', 'archived')),
    payload JSONB NOT NULL CHECK (jsonb_typeof(payload) = 'object'),
    style JSONB NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(style) = 'object'),
    provenance JSONB NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(provenance) = 'array'),
    lock_record JSONB CHECK (lock_record IS NULL OR jsonb_typeof(lock_record) = 'object'),
    PRIMARY KEY (manuscript_id, id),
    FOREIGN KEY (manuscript_id, parent_id)
        REFERENCES manuscript_nodes(manuscript_id, id)
        DEFERRABLE INITIALLY DEFERRED,
    CHECK (parent_id IS NULL OR parent_id <> id),
    UNIQUE NULLS NOT DISTINCT (manuscript_id, parent_id, order_index)
);

CREATE INDEX manuscript_nodes_parent_order_idx
    ON manuscript_nodes (manuscript_id, parent_id, order_index);

CREATE TABLE manuscript_node_revisions (
    manuscript_id UUID NOT NULL,
    node_id UUID NOT NULL,
    id UUID NOT NULL,
    sequence INTEGER NOT NULL CHECK (sequence > 0),
    parent_revision_id UUID,
    created_at TIMESTAMPTZ NOT NULL,
    actor JSONB NOT NULL CHECK (jsonb_typeof(actor) = 'object'),
    operation TEXT NOT NULL CHECK (operation IN ('create', 'edit', 'regenerate', 'restore', 'import')),
    change_summary TEXT NOT NULL CHECK (length(btrim(change_summary)) > 0),
    content_sha256 CHAR(64) NOT NULL CHECK (content_sha256 ~ '^[a-f0-9]{64}$'),
    snapshot JSONB NOT NULL CHECK (jsonb_typeof(snapshot) = 'object'),
    PRIMARY KEY (manuscript_id, node_id, id),
    UNIQUE (manuscript_id, node_id, sequence),
    FOREIGN KEY (manuscript_id, node_id)
        REFERENCES manuscript_nodes(manuscript_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (manuscript_id, node_id, parent_revision_id)
        REFERENCES manuscript_node_revisions(manuscript_id, node_id, id)
        DEFERRABLE INITIALLY DEFERRED
);

CREATE TABLE manuscript_approvals (
    manuscript_id UUID NOT NULL,
    node_id UUID NOT NULL,
    id UUID NOT NULL,
    revision_id UUID,
    status TEXT NOT NULL CHECK (status IN ('approved', 'rejected', 'revoked')),
    actor_id UUID NOT NULL,
    decided_at TIMESTAMPTZ NOT NULL,
    comment TEXT,
    PRIMARY KEY (manuscript_id, id),
    FOREIGN KEY (manuscript_id, node_id)
        REFERENCES manuscript_nodes(manuscript_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (manuscript_id, node_id, revision_id)
        REFERENCES manuscript_node_revisions(manuscript_id, node_id, id)
        DEFERRABLE INITIALLY DEFERRED
);

CREATE INDEX manuscript_revisions_node_sequence_idx
    ON manuscript_node_revisions (manuscript_id, node_id, sequence DESC);
CREATE INDEX manuscript_approvals_node_time_idx
    ON manuscript_approvals (manuscript_id, node_id, decided_at DESC);
