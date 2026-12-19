import { ChangeEvent, useEffect, useState } from "react";
import { api, friendlyError } from "../api";
import {
  Badge,
  Card,
  CommaEditor,
  Empty,
  ErrorBox,
  Field,
  LinesEditor,
  Notice,
  PageHeader,
  Spinner,
  useLoad,
} from "../components/ui";
import type {
  ApplicationFact,
  Certification,
  Education,
  Experience,
  Language,
  ProfileData,
  ProfileResponse,
  Project,
  Skill,
} from "../types";

const EMPTY: ProfileData = {
  full_name: "",
  email: "",
  phone: "",
  location: "",
  linkedin: "",
  github: "",
  portfolio: "",
  headline: "",
  summary: "",
  work_authorization: "",
  salary_expectation: "",
  cover_letter_context: "",
  years_experience: null,
  skills: [],
  experience: [],
  education: [],
  certifications: [],
  projects: [],
  languages: [],
  application_facts: [],
  preferences: {
    target_titles: [],
    target_locations: [],
    work_modes: [],
    employment_types: [],
    min_salary: null,
    currency: "",
    willing_to_relocate: null,
    notice_period: "",
  },
};

function replaceAt<T>(items: T[], index: number, patch: Partial<T>): T[] {
  return items.map((item, current) => (current === index ? { ...item, ...patch } : item));
}

function removeAt<T>(items: T[], index: number): T[] {
  return items.filter((_, current) => current !== index);
}

export default function Profile() {
  const { data, error, loading, reload } = useLoad(
    () => api.get<ProfileResponse>("/api/profile"),
    []
  );
  const [draft, setDraft] = useState<ProfileData | null>(null);
  const [verified, setVerified] = useState(false);
  const [confirmFacts, setConfirmFacts] = useState(false);
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<unknown>(null);
  const [message, setMessage] = useState<string | null>(null);

  useEffect(() => {
    if (data) {
      setDraft(JSON.parse(JSON.stringify(data.data ?? EMPTY)));
      setVerified(data.verified);
    }
  }, [data]);

  function patch<K extends keyof ProfileData>(key: K, value: ProfileData[K]) {
    setDraft((current) => (current ? { ...current, [key]: value } : current));
  }

  async function save(verifyNow = false) {
    if (!draft) return;
    setBusy(true);
    setActionError(null);
    setMessage(null);
    try {
      const payload: { data: ProfileData; verified?: boolean } = { data: draft };
      if (verifyNow) payload.verified = true;
      const result = await api.put<ProfileResponse>("/api/profile", payload);
      setVerified(result.verified);
      reload();
      setMessage(verifyNow ? "Profile saved and verified." : "Profile saved.");
    } catch (err) {
      setActionError(err);
    } finally {
      setBusy(false);
    }
  }

  async function setVerifiedState(next: boolean) {
    setBusy(true);
    setActionError(null);
    setMessage(null);
    try {
      const result = await api.post<ProfileResponse>("/api/profile/verify", { verified: next });
      setVerified(result.verified);
      reload();
      setMessage(next ? "Profile verified." : "Verification removed.");
    } catch (err) {
      setActionError(err);
    } finally {
      setBusy(false);
    }
  }

  async function importAboutMe(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    if (!file) return;
    setBusy(true);
    setActionError(null);
    setMessage(null);
    try {
      const result = await api.upload<ProfileResponse>(
        "/api/profile/import-about-me?use_ai=true",
        file
      );
      setDraft(JSON.parse(JSON.stringify(result.data ?? EMPTY)));
      setVerified(false);
      reload();
      setMessage(
        result.import_note ??
          "About-me details merged. Review them, then verify the profile."
      );
    } catch (err) {
      setActionError(err);
    } finally {
      setBusy(false);
      event.target.value = "";
    }
  }

  async function importCv(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    if (!file) return;
    setBusy(true);
    setActionError(null);
    setMessage(null);
    try {
      const result = await api.upload<ProfileResponse>("/api/profile/import?use_ai=true&save=true", file);
      setDraft(JSON.parse(JSON.stringify(result.data ?? EMPTY)));
      setVerified(false);
      reload();
      setMessage(
        result.import_note ??
          "CV imported as unverified data. Correct anything wrong, then verify the profile."
      );
    } catch (err) {
      setActionError(err);
    } finally {
      setBusy(false);
      event.target.value = "";
    }
  }

  if (loading && !draft) return <Spinner />;
  if (!draft) {
    return (
      <div>
        <ErrorBox error={error} />
        <Empty title="Profile unavailable">Reload the page.</Empty>
      </div>
    );
  }

  return (
    <div>
      <PageHeader
        title="Candidate profile"
        subtitle="One master profile. Generated documents reorganise these verified facts but never invent new ones."
        actions={
          <>
            <Badge tone={verified ? "good" : "warn"}>{verified ? "verified" : "unverified"}</Badge>
            <button className="btn" onClick={() => save(false)} disabled={busy}>
              Save
            </button>
            <button className="btn btn-primary" onClick={() => save(true)} disabled={busy}>
              Save & verify
            </button>
          </>
        }
      />

      <ErrorBox error={actionError || error} />
      {message && <Notice>{message}</Notice>}
      {!verified && (
        <div className="notice notice-warn">
          This profile is unverified. Matching, document generation and browser assistance are locked
          until you review every field and confirm the facts are accurate.
        </div>
      )}

      <Card title="Import CV / add optional details">
        <div className="grid two">
          <div>
            <label className="dropzone">
              <input type="file" accept=".pdf,.docx,.txt,.md" hidden onChange={importCv} />
              {busy ? "Importing…" : "CV or resume (PDF, DOCX, TXT, MD)"}
            </label>
            <label className="dropzone" style={{ marginTop: 10 }}>
              <input type="file" accept=".pdf,.docx,.txt,.md" hidden onChange={importAboutMe} />
              {busy ? "Importing…" : "Optional: about me / cover-letter details"}
            </label>
            <p className="help" style={{ marginTop: 8 }}>
              The optional file is merged into your profile, can add application facts, and is used
              to write more specific cover letters. Nothing is verified until you review and confirm.
            </p>
          </div>
          <div>
            <Field label="Profile completeness">
              <div className="progress">
                <span style={{ width: `${data?.completeness ?? 0}%` }} />
              </div>
            </Field>
            <div className="row gap wrap">
              <span className="muted small">{data?.completeness ?? 0}% complete</span>
              {data?.imported_from && (
                <span className="muted small">Imported from {data.imported_from}</span>
              )}
            </div>
            <label className="checkbox-line" style={{ marginTop: 12 }}>
              <input
                type="checkbox"
                checked={confirmFacts}
                onChange={(event) => setConfirmFacts(event.target.checked)}
              />
              I have reviewed every field and confirm these facts are accurate.
            </label>
            <div className="row gap">
              <button
                className="btn btn-primary btn-small"
                disabled={!confirmFacts || busy}
                onClick={() => setVerifiedState(true)}
              >
                Verify profile
              </button>
              {verified && (
                <button className="btn btn-small" onClick={() => setVerifiedState(false)} disabled={busy}>
                  Remove verification
                </button>
              )}
            </div>
          </div>
        </div>
        <Field
          label="Cover-letter context / about me"
          hint="Editable notes used when drafting cover letters. Add motivations, projects, achievements, or role-specific context."
        >
          <textarea
            rows={5}
            value={draft.cover_letter_context}
            onChange={(event) => patch("cover_letter_context", event.target.value)}
          />
        </Field>
      </Card>

      <Card title="Identity & summary">
        <div className="form-grid">
          <Field label="Full name">
            <input value={draft.full_name} onChange={(e) => patch("full_name", e.target.value)} />
          </Field>
          <Field label="Email">
            <input value={draft.email} onChange={(e) => patch("email", e.target.value)} />
          </Field>
          <Field label="Phone">
            <input value={draft.phone} onChange={(e) => patch("phone", e.target.value)} />
          </Field>
          <Field label="Location">
            <input value={draft.location} onChange={(e) => patch("location", e.target.value)} />
          </Field>
          <Field label="Work authorization" hint="Optional. Never inferred.">
            <input
              value={draft.work_authorization}
              onChange={(e) => patch("work_authorization", e.target.value)}
              placeholder="e.g. Authorized to work in …"
            />
          </Field>
          <Field label="Years of experience" hint="Leave blank to derive from dated roles.">
            <input
              type="number"
              step="0.5"
              min="0"
              value={draft.years_experience ?? ""}
              onChange={(e) =>
                patch("years_experience", e.target.value === "" ? null : Number(e.target.value))
              }
            />
          </Field>
          <Field label="Salary expectation" hint="Optional.">
            <input
              value={draft.salary_expectation}
              onChange={(e) => patch("salary_expectation", e.target.value)}
            />
          </Field>
          <Field label="Professional headline">
            <input value={draft.headline} onChange={(e) => patch("headline", e.target.value)} />
          </Field>
        </div>
        <Field label="Professional summary">
          <textarea
            rows={4}
            value={draft.summary}
            onChange={(e) => patch("summary", e.target.value)}
          />
        </Field>
        <div className="form-grid">
          <Field label="LinkedIn">
            <input value={draft.linkedin} onChange={(e) => patch("linkedin", e.target.value)} />
          </Field>
          <Field label="GitHub">
            <input value={draft.github} onChange={(e) => patch("github", e.target.value)} />
          </Field>
          <Field label="Portfolio">
            <input value={draft.portfolio} onChange={(e) => patch("portfolio", e.target.value)} />
          </Field>
        </div>
      </Card>

      <Card
        title={`Application facts (${draft.application_facts.length})`}
        actions={
          <button
            className="btn btn-small"
            onClick={() =>
              patch("application_facts", [
                ...draft.application_facts,
                { key: "", label: "", value: "", source: "user" },
              ])
            }
          >
            Add fact
          </button>
        }
      >
        <p className="help">
          Verified facts used to fill application forms and answer standard questions
          (sponsorship, salary, notice, relocation, clearance, availability). Add them here or
          import an about-me file. The app never invents missing facts.
        </p>
        {!draft.application_facts.length && <Empty title="No application facts yet" />}
        {draft.application_facts.map((fact, index) => (
          <div className="list-item" key={index}>
            <div className="grid three grow">
              <Field label="Key" hint="e.g. visa_sponsorship">
                <input
                  value={fact.key}
                  onChange={(event) =>
                    patch(
                      "application_facts",
                      replaceAt<ApplicationFact>(draft.application_facts, index, {
                        key: event.target.value,
                      })
                    )
                  }
                />
              </Field>
              <Field label="Question / label">
                <input
                  value={fact.label}
                  onChange={(event) =>
                    patch(
                      "application_facts",
                      replaceAt<ApplicationFact>(draft.application_facts, index, {
                        label: event.target.value,
                      })
                    )
                  }
                />
              </Field>
              <Field label="Your verified answer">
                <input
                  value={fact.value}
                  onChange={(event) =>
                    patch(
                      "application_facts",
                      replaceAt<ApplicationFact>(draft.application_facts, index, {
                        value: event.target.value,
                      })
                    )
                  }
                />
              </Field>
            </div>
            <button
              className="btn btn-small btn-danger"
              onClick={() => patch("application_facts", removeAt(draft.application_facts, index))}
            >
              Remove
            </button>
          </div>
        ))}
      </Card>

      <Card
        title={`Skills (${draft.skills.length})`}
        actions={
          <button
            className="btn btn-small"
            onClick={() => patch("skills", [...draft.skills, { name: "", level: "", evidence: "", source: "user" }])}
          >
            Add skill
          </button>
        }
      >
        {!draft.skills.length && <Empty title="No skills yet" />}
        {draft.skills.map((skill, index) => (
          <div className="list-item" key={index}>
            <div className="grid three grow">
              <Field label="Skill">
                <input
                  value={skill.name}
                  onChange={(e) => patch("skills", replaceAt<Skill>(draft.skills, index, { name: e.target.value }))}
                />
              </Field>
              <Field label="Level">
                <input
                  value={skill.level}
                  placeholder="e.g. advanced"
                  onChange={(e) => patch("skills", replaceAt<Skill>(draft.skills, index, { level: e.target.value }))}
                />
              </Field>
              <Field label="Evidence">
                <input
                  value={skill.evidence}
                  placeholder="Where you used it"
                  onChange={(e) => patch("skills", replaceAt<Skill>(draft.skills, index, { evidence: e.target.value }))}
                />
              </Field>
            </div>
            <button
              className="btn btn-small btn-danger"
              onClick={() => patch("skills", removeAt(draft.skills, index))}
            >
              Remove
            </button>
          </div>
        ))}
      </Card>

      <Card
        title={`Experience (${draft.experience.length})`}
        actions={
          <button
            className="btn btn-small"
            onClick={() =>
              patch("experience", [
                ...draft.experience,
                {
                  employer: "",
                  title: "",
                  start_date: "",
                  end_date: "",
                  location: "",
                  responsibilities: [],
                  achievements: [],
                  source: "user",
                },
              ])
            }
          >
            Add role
          </button>
        }
      >
        {!draft.experience.length && <Empty title="No experience added" />}
        {draft.experience.map((item, index) => (
          <details key={index} open={index === 0}>
            <summary>
              {item.title || "Role"} {item.employer ? `at ${item.employer}` : ""}
            </summary>
            <div className="form-grid">
              <Field label="Employer">
                <input
                  value={item.employer}
                  onChange={(e) =>
                    patch("experience", replaceAt<Experience>(draft.experience, index, { employer: e.target.value }))
                  }
                />
              </Field>
              <Field label="Title">
                <input
                  value={item.title}
                  onChange={(e) =>
                    patch("experience", replaceAt<Experience>(draft.experience, index, { title: e.target.value }))
                  }
                />
              </Field>
              <Field label="Start">
                <input
                  value={item.start_date}
                  placeholder="2021-03"
                  onChange={(e) =>
                    patch("experience", replaceAt<Experience>(draft.experience, index, { start_date: e.target.value }))
                  }
                />
              </Field>
              <Field label="End" hint="Blank or 'present' means current.">
                <input
                  value={item.end_date}
                  placeholder="present"
                  onChange={(e) =>
                    patch("experience", replaceAt<Experience>(draft.experience, index, { end_date: e.target.value }))
                  }
                />
              </Field>
              <Field label="Location">
                <input
                  value={item.location}
                  onChange={(e) =>
                    patch("experience", replaceAt<Experience>(draft.experience, index, { location: e.target.value }))
                  }
                />
              </Field>
            </div>
            <Field label="Responsibilities" hint="One per line.">
              <LinesEditor
                values={item.responsibilities}
                onChange={(values) =>
                  patch("experience", replaceAt<Experience>(draft.experience, index, { responsibilities: values }))
                }
              />
            </Field>
            <Field label="Achievements" hint="Only real, verifiable results.">
              <LinesEditor
                values={item.achievements}
                onChange={(values) =>
                  patch("experience", replaceAt<Experience>(draft.experience, index, { achievements: values }))
                }
              />
            </Field>
            <button
              className="btn btn-small btn-danger"
              onClick={() => patch("experience", removeAt(draft.experience, index))}
            >
              Remove role
            </button>
          </details>
        ))}
      </Card>

      <div className="grid two">
        <Card
          title={`Education (${draft.education.length})`}
          actions={
            <button
              className="btn btn-small"
              onClick={() =>
                patch("education", [
                  ...draft.education,
                  { institution: "", degree: "", field: "", start_date: "", end_date: "", source: "user" },
                ])
              }
            >
              Add
            </button>
          }
        >
          {draft.education.map((item, index) => (
            <div className="list-item" key={index}>
              <div className="grid two grow">
                <Field label="Institution">
                  <input
                    value={item.institution}
                    onChange={(e) =>
                      patch("education", replaceAt<Education>(draft.education, index, { institution: e.target.value }))
                    }
                  />
                </Field>
                <Field label="Degree">
                  <input
                    value={item.degree}
                    onChange={(e) =>
                      patch("education", replaceAt<Education>(draft.education, index, { degree: e.target.value }))
                    }
                  />
                </Field>
                <Field label="Field">
                  <input
                    value={item.field}
                    onChange={(e) =>
                      patch("education", replaceAt<Education>(draft.education, index, { field: e.target.value }))
                    }
                  />
                </Field>
                <Field label="Years">
                  <input
                    value={`${item.start_date}${item.end_date ? ` – ${item.end_date}` : ""}`}
                    placeholder="2016 – 2020"
                    onChange={(e) => {
                      const [start, end] = e.target.value.split("–").map((part) => part.trim());
                      patch(
                        "education",
                        replaceAt<Education>(draft.education, index, {
                          start_date: start ?? "",
                          end_date: end ?? "",
                        })
                      );
                    }}
                  />
                </Field>
              </div>
              <button
                className="btn btn-small btn-danger"
                onClick={() => patch("education", removeAt(draft.education, index))}
              >
                Remove
              </button>
            </div>
          ))}
        </Card>

        <Card
          title={`Certifications (${draft.certifications.length})`}
          actions={
            <button
              className="btn btn-small"
              onClick={() =>
                patch("certifications", [
                  ...draft.certifications,
                  { name: "", issuer: "", date: "", source: "user" },
                ])
              }
            >
              Add
            </button>
          }
        >
          {draft.certifications.map((item, index) => (
            <div className="list-item" key={index}>
              <div className="grid two grow">
                <Field label="Name">
                  <input
                    value={item.name}
                    onChange={(e) =>
                      patch(
                        "certifications",
                        replaceAt<Certification>(draft.certifications, index, { name: e.target.value })
                      )
                    }
                  />
                </Field>
                <Field label="Issuer">
                  <input
                    value={item.issuer}
                    onChange={(e) =>
                      patch(
                        "certifications",
                        replaceAt<Certification>(draft.certifications, index, { issuer: e.target.value })
                      )
                    }
                  />
                </Field>
                <Field label="Date">
                  <input
                    value={item.date}
                    onChange={(e) =>
                      patch(
                        "certifications",
                        replaceAt<Certification>(draft.certifications, index, { date: e.target.value })
                      )
                    }
                  />
                </Field>
              </div>
              <button
                className="btn btn-small btn-danger"
                onClick={() => patch("certifications", removeAt(draft.certifications, index))}
              >
                Remove
              </button>
            </div>
          ))}
        </Card>
      </div>

      <div className="grid two">
        <Card
          title={`Projects (${draft.projects.length})`}
          actions={
            <button
              className="btn btn-small"
              onClick={() =>
                patch("projects", [
                  ...draft.projects,
                  { name: "", description: "", url: "", highlights: [], source: "user" },
                ])
              }
            >
              Add
            </button>
          }
        >
          {draft.projects.map((item, index) => (
            <details key={index}>
              <summary>{item.name || "Project"}</summary>
              <Field label="Name">
                <input
                  value={item.name}
                  onChange={(e) =>
                    patch("projects", replaceAt<Project>(draft.projects, index, { name: e.target.value }))
                  }
                />
              </Field>
              <Field label="URL">
                <input
                  value={item.url}
                  onChange={(e) =>
                    patch("projects", replaceAt<Project>(draft.projects, index, { url: e.target.value }))
                  }
                />
              </Field>
              <Field label="Description">
                <textarea
                  rows={2}
                  value={item.description}
                  onChange={(e) =>
                    patch("projects", replaceAt<Project>(draft.projects, index, { description: e.target.value }))
                  }
                />
              </Field>
              <Field label="Highlights">
                <LinesEditor
                  values={item.highlights}
                  onChange={(values) =>
                    patch("projects", replaceAt<Project>(draft.projects, index, { highlights: values }))
                  }
                />
              </Field>
              <button
                className="btn btn-small btn-danger"
                onClick={() => patch("projects", removeAt(draft.projects, index))}
              >
                Remove
              </button>
            </details>
          ))}
        </Card>

        <Card
          title={`Languages (${draft.languages.length})`}
          actions={
            <button
              className="btn btn-small"
              onClick={() =>
                patch("languages", [
                  ...draft.languages,
                  { name: "", level: "", source: "user" },
                ])
              }
            >
              Add
            </button>
          }
        >
          {draft.languages.map((item, index) => (
            <div className="list-item" key={index}>
              <div className="grid two grow">
                <Field label="Language">
                  <input
                    value={item.name}
                    onChange={(e) =>
                      patch("languages", replaceAt<Language>(draft.languages, index, { name: e.target.value }))
                    }
                  />
                </Field>
                <Field label="Level">
                  <input
                    value={item.level}
                    onChange={(e) =>
                      patch("languages", replaceAt<Language>(draft.languages, index, { level: e.target.value }))
                    }
                  />
                </Field>
              </div>
              <button
                className="btn btn-small btn-danger"
                onClick={() => patch("languages", removeAt(draft.languages, index))}
              >
                Remove
              </button>
            </div>
          ))}
        </Card>
      </div>

      <Card title="Work preferences">
        <div className="grid two">
          <Field label="Target titles">
            <CommaEditor
              values={draft.preferences.target_titles}
              onChange={(values) =>
                patch("preferences", { ...draft.preferences, target_titles: values })
              }
            />
          </Field>
          <Field label="Target locations">
            <CommaEditor
              values={draft.preferences.target_locations}
              onChange={(values) =>
                patch("preferences", { ...draft.preferences, target_locations: values })
              }
            />
          </Field>
          <Field label="Work modes">
            <CommaEditor
              values={draft.preferences.work_modes}
              onChange={(values) => patch("preferences", { ...draft.preferences, work_modes: values })}
              placeholder="remote, hybrid"
            />
          </Field>
          <Field label="Employment types">
            <CommaEditor
              values={draft.preferences.employment_types}
              onChange={(values) =>
                patch("preferences", { ...draft.preferences, employment_types: values })
              }
              placeholder="full-time, contract"
            />
          </Field>
          <Field label="Minimum salary">
            <input
              type="number"
              value={draft.preferences.min_salary ?? ""}
              onChange={(e) =>
                patch("preferences", {
                  ...draft.preferences,
                  min_salary: e.target.value === "" ? null : Number(e.target.value),
                })
              }
            />
          </Field>
          <Field label="Currency">
            <input
              value={draft.preferences.currency}
              onChange={(e) => patch("preferences", { ...draft.preferences, currency: e.target.value })}
            />
          </Field>
          <Field label="Willing to relocate">
            <select
              value={
                draft.preferences.willing_to_relocate === null
                  ? "unknown"
                  : draft.preferences.willing_to_relocate
                    ? "yes"
                    : "no"
              }
              onChange={(e) =>
                patch("preferences", {
                  ...draft.preferences,
                  willing_to_relocate:
                    e.target.value === "unknown" ? null : e.target.value === "yes",
                })
              }
            >
              <option value="unknown">Not specified</option>
              <option value="yes">Yes</option>
              <option value="no">No</option>
            </select>
          </Field>
          <Field label="Notice period">
            <input
              value={draft.preferences.notice_period}
              onChange={(e) =>
                patch("preferences", { ...draft.preferences, notice_period: e.target.value })
              }
            />
          </Field>
        </div>
      </Card>

      <div className="row gap">
        <button className="btn btn-primary" onClick={() => save(false)} disabled={busy}>
          Save profile
        </button>
        <button className="btn" onClick={() => save(true)} disabled={busy}>
          Save & verify
        </button>
      </div>
    </div>
  );
}
