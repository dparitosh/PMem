CREATE TABLE eif_project_members (
    organization_id TEXT NOT NULL CHECK (length(btrim(organization_id)) > 0),
    project_id TEXT NOT NULL CHECK (length(btrim(project_id)) > 0),
    principal_issuer TEXT NOT NULL CHECK (length(btrim(principal_issuer)) > 0),
    principal_subject TEXT NOT NULL CHECK (length(btrim(principal_subject)) > 0),
    display_name TEXT NOT NULL CHECK (length(btrim(display_name)) > 0),
    active BOOLEAN NOT NULL DEFAULT TRUE,
    PRIMARY KEY (organization_id, project_id, principal_issuer, principal_subject)
);

CREATE TABLE eif_project_approval_roles (
    organization_id TEXT NOT NULL,
    project_id TEXT NOT NULL,
    principal_issuer TEXT NOT NULL,
    principal_subject TEXT NOT NULL,
    approval_role TEXT NOT NULL CHECK (approval_role IN (
        'evidence_reviewer', 'release_authorizer', 'rca_reviewer', 'decision_reviewer'
    )),
    assigned_by TEXT NOT NULL CHECK (length(btrim(assigned_by)) > 0),
    assigned_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (organization_id, project_id, principal_issuer, principal_subject, approval_role),
    FOREIGN KEY (organization_id, project_id, principal_issuer, principal_subject)
        REFERENCES eif_project_members (organization_id, project_id, principal_issuer, principal_subject)
);
