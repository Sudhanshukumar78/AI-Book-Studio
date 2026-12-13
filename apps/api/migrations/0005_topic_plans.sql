-- P5 stores editable topic trees as immutable, scoped plan versions.
CREATE TABLE topic_plans (
    id UUID PRIMARY KEY,
    project_id UUID NOT NULL REFERENCES projects(id) ON DELETE RESTRICT,
    title VARCHAR(500) NOT NULL CHECK (length(btrim(title)) > 0),
    brief TEXT NOT NULL CHECK (length(btrim(brief)) >= 20),
    current_version INTEGER NOT NULL CHECK (current_version > 0),
    created_by UUID NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    UNIQUE (project_id, id)
);

CREATE TABLE topic_plan_versions (
    id UUID PRIMARY KEY,
    project_id UUID NOT NULL,
    plan_id UUID NOT NULL,
    version INTEGER NOT NULL CHECK (version > 0),
    title VARCHAR(500) NOT NULL CHECK (length(btrim(title)) > 0),
    brief TEXT NOT NULL CHECK (length(btrim(brief)) >= 20),
    tree JSONB NOT NULL CHECK (jsonb_typeof(tree) = 'array'),
    tree_sha256 CHAR(64) NOT NULL CHECK (tree_sha256 ~ '^[a-f0-9]{64}$'),
    operation TEXT NOT NULL CHECK (operation IN ('generated', 'edited', 'regenerated', 'locked')),
    target_node_id UUID,
    scope TEXT CHECK (scope IS NULL OR scope IN ('node', 'subtree')),
    model VARCHAR(120),
    provider_response_id VARCHAR(200),
    created_by UUID NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    created_at TIMESTAMPTZ NOT NULL,
    UNIQUE (plan_id, version),
    UNIQUE (project_id, id),
    FOREIGN KEY (project_id, plan_id) REFERENCES topic_plans(project_id, id) ON DELETE RESTRICT
);

CREATE INDEX topic_plan_versions_history_idx ON topic_plan_versions (plan_id, version DESC);

CREATE TABLE topic_plan_reviews (
    id UUID PRIMARY KEY,
    project_id UUID NOT NULL,
    version_id UUID NOT NULL UNIQUE,
    plan_id UUID NOT NULL,
    reviewer_id UUID NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    decision TEXT NOT NULL CHECK (decision IN ('approved', 'rejected')),
    comment TEXT CHECK (comment IS NULL OR length(comment) <= 2000),
    created_at TIMESTAMPTZ NOT NULL,
    FOREIGN KEY (project_id, version_id) REFERENCES topic_plan_versions(project_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (project_id, plan_id) REFERENCES topic_plans(project_id, id) ON DELETE RESTRICT
);
