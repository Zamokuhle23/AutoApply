import { useEffect, useState } from "react";
import { api } from "../api";
import {
  Badge,
  Card,
  Empty,
  ErrorBox,
  Field,
  LinesEditor,
  Notice,
  PageHeader,
  Score,
  Spinner,
  useLoad,
} from "../components/ui";

type Campaign = {
  id: number;
  name: string;
  auto_send: boolean;
  status: string;
};

type Startup = {
  id: number;
  name: string;
  website: string;
  research_status: string;
  opportunity_status: string;
  opportunity_error: string;
};

type Profile = {
  headline: string;
  capabilities: string[];
  positioning: string;
  constraints: string[];
};

type Evidence = {
  id: string;
  url: string;
  page_title: string;
  quote: string;
  confidence: number;
};

type Opportunity = {
  id: number;
  startup_id: number;
  business_area: string;
  title: string;
  observed_context: string;
  opportunity: string;
  proposed_contribution: string;
  expected_outcome: string;
  why_skills_relevant: string;
  introduction_angle: string;
  relevant_skills: string[];
  evidence: Evidence[];
  assumptions: string[];
  unknowns: string[];
  business_relevance: number;
  evidence_strength: number;
  technical_feasibility: number;
  capability_alignment: number;
  potential_impact: number;
  specificity: number;
  overall_score: number;
  evidence_confidence: number;
  rank: number;
  is_primary: boolean;
  status: string;
  review_notes: string;
  duplicate_warning: string;
  manual_overrides: string[];
};

const EMPTY_PROFILE: Profile = {
  headline: "",
  capabilities: [],
  positioning: "",
  constraints: [],
};

export default function FounderOpportunities() {
  const campaignsLoad = useLoad(
    () => api.get<Campaign[]>("/api/founder-outreach/campaigns"),
    []
  );
  const profileLoad = useLoad(
    () => api.get<Profile>("/api/founder-outreach/settings/opportunity-profile"),
    []
  );
  const [campaignId, setCampaignId] = useState("");
  const [startupId, setStartupId] = useState("");
  const [profile, setProfile] = useState<Profile>(EMPTY_PROFILE);
  const [editingId, setEditingId] = useState<number | null>(null);
  const [edit, setEdit] = useState({
    title: "",
    proposed_contribution: "",
    expected_outcome: "",
    review_notes: "",
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [message, setMessage] = useState<string | null>(null);

  useEffect(() => {
    if (!campaignId && campaignsLoad.data?.length) {
      setCampaignId(String(campaignsLoad.data[0].id));
    }
  }, [campaignsLoad.data, campaignId]);

  useEffect(() => {
    if (profileLoad.data) setProfile(profileLoad.data);
  }, [profileLoad.data]);

  const startupsLoad = useLoad(
    () =>
      campaignId
        ? api.get<Startup[]>(`/api/founder-outreach/startups?campaign_id=${campaignId}`)
        : Promise.resolve([] as Startup[]),
    [campaignId]
  );
  const opportunitiesLoad = useLoad(
    () =>
      campaignId
        ? api.get<Opportunity[]>(
            `/api/founder-outreach/opportunities?campaign_id=${campaignId}`
          )
        : Promise.resolve([] as Opportunity[]),
    [campaignId]
  );

  useEffect(() => {
    if (!startupId && startupsLoad.data?.length) {
      setStartupId(String(startupsLoad.data[0].id));
    }
  }, [startupsLoad.data, startupId]);

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      await action();
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  async function saveProfile() {
    await run(async () => {
      await api.put("/api/founder-outreach/settings/opportunity-profile", profile);
      profileLoad.reload();
      setMessage("Opportunity profile saved.");
    });
  }

  async function generate() {
    if (!startupId) {
      setError("Select a startup first.");
      return;
    }
    await run(async () => {
      const result = await api.post<{
        status: string;
        error: string;
        opportunities: Opportunity[];
      }>(`/api/founder-outreach/startups/${startupId}/opportunities?force=true`);
      opportunitiesLoad.reload();
      startupsLoad.reload();
      if (result.status === "failed") {
        setError(result.error || "Opportunity generation failed.");
      } else if (result.status === "no_strong_match") {
        setMessage("No credible evidence-backed opportunity was found for this startup.");
      } else {
        setMessage(
          `Generated ${result.opportunities.length} opportunity match(es). Review before approval.`
        );
      }
    });
  }

  async function approve(opportunity: Opportunity) {
    await run(async () => {
      await api.post(`/api/founder-outreach/opportunities/${opportunity.id}/approve`, {
        notes: "Approved in opportunity review.",
      });
      opportunitiesLoad.reload();
      setMessage("Opportunity approved as primary.");
    });
  }

  async function reject(opportunity: Opportunity) {
    if (!window.confirm("Reject this opportunity?")) return;
    await run(async () => {
      await api.post(`/api/founder-outreach/opportunities/${opportunity.id}/reject`, {
        reason: "Rejected in opportunity review.",
      });
      opportunitiesLoad.reload();
      setMessage("Opportunity rejected.");
    });
  }

  function beginEdit(opportunity: Opportunity) {
    setEditingId(opportunity.id);
    setEdit({
      title: opportunity.title,
      proposed_contribution: opportunity.proposed_contribution,
      expected_outcome: opportunity.expected_outcome,
      review_notes: opportunity.review_notes,
    });
  }

  async function saveEdit(opportunity: Opportunity) {
    await run(async () => {
      await api.patch(`/api/founder-outreach/opportunities/${opportunity.id}`, edit);
      setEditingId(null);
      opportunitiesLoad.reload();
      setMessage("Opportunity updated and returned to draft for review.");
    });
  }

  const startupNames = new Map((startupsLoad.data ?? []).map((item) => [item.id, item.name]));
  const selectedStartup = (startupsLoad.data ?? []).find(
    (item) => String(item.id) === startupId
  );

  return (
    <div>
      <PageHeader
        title="Founder opportunities"
        subtitle="Evidence-backed opportunity matching for approved startup research. No emails are generated here."
      />
      <ErrorBox
        error={
          error ||
          campaignsLoad.error ||
          profileLoad.error ||
          startupsLoad.error ||
          opportunitiesLoad.error
        }
      />
      {message && <Notice>{message}</Notice>}
      <Notice tone="warn">
        Opportunities are hypotheses, not confirmed company problems. Only approved research is used,
        and approval does not send anything.
      </Notice>

      <div className="split">
        <div>
          <Card
            title="Editable capability profile"
            actions={
              <button className="btn" onClick={saveProfile} disabled={busy}>
                Save profile
              </button>
            }
          >
            <div className="form-grid">
              <Field label="Headline">
                <input
                  value={profile.headline}
                  onChange={(event) =>
                    setProfile({ ...profile, headline: event.target.value })
                  }
                />
              </Field>
              <Field label="Capabilities" hint="One capability per line. Only these may be claimed.">
                <LinesEditor
                  values={profile.capabilities}
                  onChange={(capabilities) => setProfile({ ...profile, capabilities })}
                  rows={8}
                />
              </Field>
              <Field label="Positioning">
                <textarea
                  rows={3}
                  value={profile.positioning}
                  onChange={(event) =>
                    setProfile({ ...profile, positioning: event.target.value })
                  }
                />
              </Field>
              <Field label="Guardrails" hint="One constraint per line.">
                <LinesEditor
                  values={profile.constraints}
                  onChange={(constraints) => setProfile({ ...profile, constraints })}
                  rows={3}
                />
              </Field>
            </div>
          </Card>

          <Card title="Generate opportunities">
            <div className="form-grid">
              <Field label="Campaign">
                <select
                  value={campaignId}
                  onChange={(event) => {
                    setCampaignId(event.target.value);
                    setStartupId("");
                  }}
                >
                  <option value="">Select a campaign...</option>
                  {(campaignsLoad.data ?? []).map((campaign) => (
                    <option key={campaign.id} value={campaign.id}>
                      {campaign.name} {campaign.auto_send ? "(auto-send on)" : "(auto-send off)"}
                    </option>
                  ))}
                </select>
              </Field>
              <Field label="Startup">
                <select value={startupId} onChange={(event) => setStartupId(event.target.value)}>
                  <option value="">Select a startup...</option>
                  {(startupsLoad.data ?? []).map((startup) => (
                    <option key={startup.id} value={startup.id}>
                      {startup.name} - research {startup.research_status}
                    </option>
                  ))}
                </select>
              </Field>
            </div>
            {selectedStartup && (
              <p className="muted">
                Research: {selectedStartup.research_status} · Opportunity status:{" "}
                {selectedStartup.opportunity_status}
                {selectedStartup.opportunity_error ? ` · ${selectedStartup.opportunity_error}` : ""}
              </p>
            )}
            <div className="row gap">
              <button className="btn btn-primary" onClick={generate} disabled={busy || !startupId}>
                Generate / regenerate
              </button>
              {busy && <Spinner label="Matching opportunities..." />}
            </div>
            <p className="muted">
              Approval of the research profile is required. The engine returns no opportunity when
              evidence is insufficient.
            </p>
          </Card>

          <Card title="Ranked opportunities">
            {opportunitiesLoad.loading && <Spinner />}
            {!opportunitiesLoad.loading && !(opportunitiesLoad.data ?? []).length && (
              <Empty title="No opportunities yet">
                Generate matching for a startup with an approved research profile.
              </Empty>
            )}
            {(opportunitiesLoad.data ?? []).map((opportunity) => (
              <div className="card" key={opportunity.id} style={{ marginBottom: 16 }}>
                <div className="card-head">
                  <div>
                    <h3>
                      {opportunity.is_primary && <Badge tone="good">Primary</Badge>}{" "}
                      {opportunity.title}
                    </h3>
                    <p className="muted">
                      {startupNames.get(opportunity.startup_id) ?? `Startup #${opportunity.startup_id}`}
                      {" · "}
                      {opportunity.business_area}
                    </p>
                  </div>
                  <div className="row gap">
                    <Badge tone={opportunity.status === "approved" ? "good" : opportunity.status === "rejected" ? "bad" : "info"}>
                      {opportunity.status}
                    </Badge>
                    <Score value={opportunity.overall_score} />
                  </div>
                </div>
                {opportunity.duplicate_warning && (
                  <Notice tone="warn">{opportunity.duplicate_warning}</Notice>
                )}
                <div className="form-grid">
                  <div>
                    <strong>Observed context</strong>
                    <p>{opportunity.observed_context}</p>
                  </div>
                  <div>
                    <strong>Opportunity</strong>
                    <p>{opportunity.opportunity}</p>
                  </div>
                  <div>
                    <strong>Proposed contribution</strong>
                    <p>{opportunity.proposed_contribution}</p>
                  </div>
                  <div>
                    <strong>Expected business outcome</strong>
                    <p>{opportunity.expected_outcome}</p>
                  </div>
                  <div>
                    <strong>Why this fits my skills</strong>
                    <p>{opportunity.why_skills_relevant}</p>
                  </div>
                  <div>
                    <strong>How to introduce it</strong>
                    <p>{opportunity.introduction_angle}</p>
                  </div>
                </div>
                <div className="row gap wrap">
                  <Badge>Business {opportunity.business_relevance}</Badge>
                  <Badge>Evidence {opportunity.evidence_strength}</Badge>
                  <Badge>Feasibility {opportunity.technical_feasibility}</Badge>
                  <Badge>Capability fit {opportunity.capability_alignment}</Badge>
                  <Badge>Impact {opportunity.potential_impact}</Badge>
                  <Badge>Specificity {opportunity.specificity}</Badge>
                </div>
                <div className="split" style={{ marginTop: 12 }}>
                  <div>
                    <strong>Relevant capabilities</strong>
                    <div className="tags">
                      {opportunity.relevant_skills.map((skill) => (
                        <span className="tag" key={skill}>{skill}</span>
                      ))}
                    </div>
                    <strong>Assumptions</strong>
                    {opportunity.assumptions.length ? (
                      <ul>{opportunity.assumptions.map((item) => <li key={item}>{item}</li>)}</ul>
                    ) : <p className="muted">None recorded.</p>}
                    <strong>Unknowns</strong>
                    {opportunity.unknowns.length ? (
                      <ul>{opportunity.unknowns.map((item) => <li key={item}>{item}</li>)}</ul>
                    ) : <p className="muted">None recorded.</p>}
                  </div>
                  <div>
                    <strong>Evidence</strong>
                    {opportunity.evidence.length ? (
                      <ol>
                        {opportunity.evidence.map((item) => (
                          <li key={`${opportunity.id}-${item.id}`}>
                            <a href={item.url} target="_blank" rel="noreferrer">
                              {item.page_title || item.url}
                            </a>
                            <blockquote>{item.quote}</blockquote>
                          </li>
                        ))}
                      </ol>
                    ) : <p className="muted">No supporting evidence.</p>}
                    {opportunity.review_notes && <p><em>{opportunity.review_notes}</em></p>}
                  </div>
                </div>
                {editingId === opportunity.id ? (
                  <div className="form-grid">
                    <Field label="Title">
                      <input value={edit.title} onChange={(event) => setEdit({ ...edit, title: event.target.value })} />
                    </Field>
                    <Field label="Proposed contribution">
                      <textarea rows={3} value={edit.proposed_contribution} onChange={(event) => setEdit({ ...edit, proposed_contribution: event.target.value })} />
                    </Field>
                    <Field label="Expected outcome">
                      <textarea rows={2} value={edit.expected_outcome} onChange={(event) => setEdit({ ...edit, expected_outcome: event.target.value })} />
                    </Field>
                    <Field label="Review notes">
                      <textarea rows={2} value={edit.review_notes} onChange={(event) => setEdit({ ...edit, review_notes: event.target.value })} />
                    </Field>
                    <div className="row gap">
                      <button className="btn btn-primary" onClick={() => saveEdit(opportunity)} disabled={busy}>Save edit</button>
                      <button className="btn" onClick={() => setEditingId(null)}>Cancel</button>
                    </div>
                  </div>
                ) : (
                  <div className="row gap" style={{ marginTop: 12 }}>
                    <button className="btn" onClick={() => beginEdit(opportunity)}>Edit</button>
                    <button className="btn btn-primary" onClick={() => approve(opportunity)} disabled={busy || opportunity.status === "approved" || opportunity.status === "rejected"}>Approve</button>
                    <button className="btn" onClick={() => reject(opportunity)} disabled={busy || opportunity.status === "rejected"}>Reject</button>
                  </div>
                )}
              </div>
            ))}
          </Card>
        </div>
      </div>
    </div>
  );
}
