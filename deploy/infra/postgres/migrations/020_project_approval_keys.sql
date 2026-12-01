CREATE TABLE eif_project_approval_keys (
    organization_id TEXT NOT NULL,
    project_id TEXT NOT NULL,
    principal_issuer TEXT NOT NULL,
    principal_subject TEXT NOT NULL,
    key_id TEXT NOT NULL UNIQUE,
    salt TEXT NOT NULL,
    digest TEXT NOT NULL,
    issued_by TEXT NOT NULL,
    issued_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (organization_id, project_id, principal_issuer, principal_subject),
    FOREIGN KEY (organization_id, project_id, principal_issuer, principal_subject)
        REFERENCES eif_project_members (organization_id, project_id, principal_issuer, principal_subject)
);
