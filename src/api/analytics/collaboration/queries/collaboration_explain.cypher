// Explain query for a single collaboration pair.
//
// Reconciliation invariant:
//   For any pair, sum(sub_score over enabled layers) == total_collaboration_score
//   as the scoring query returns it for that pair under the same definitional
//   config.
//
// This is the only thing that makes the explanation an explanation rather than a
// plausible-looking second opinion. Every block below therefore reproduces the
// scoring query's MATCH, WHERE, canonicalisation and count expression verbatim,
// and returns the raw evidence count — never a damped score. Damping is applied
// in Python per LAYER_DAMPING, so the two authorities (this query and the
// scoring query) cannot drift on the count.
//
// Each block adds:
//   - a pair predicate inside the MATCH, on the block's own two person
//     variables, so expansion is bounded to the two requested people rather
//     than every pair in the graph,
//   - an orientation-agnostic pair predicate after canonicalisation
//     (identical in all 18 blocks; the orientation contract),
//   - a per-layer artifact list, de-duplicated by value and capped at
//     $artifact_limit,
//   - artifacts_total, the distinct count of that list,
//   - roles, present only on the nine directional layers.
//
// evidence_count uses exactly the scoring query's count expression: plain where
// the score is plain (layers 1, 2 and 5), DISTINCT where it is DISTINCT. The
// artifact list is always DISTINCT; for layers 1, 2 and 5 it can therefore be
// shorter than evidence_count, because a traversal can bind the same artifact
// more than once (layer 2 alternates REVIEWED_BY|REQUESTED_REVIEWER).

// 1. Reporter-Assignee loops on Jira Issues
MATCH (reporter:Person)-[:REPORTED_BY]-(work:Issue)-[:ASSIGNED_TO]-(assignee:Person)
WHERE $include_reporter_assignee
  AND elementId(reporter) <> elementId(assignee)
  AND work.created_at >= datetime() - duration({days: $lookback_days})
  AND ((reporter.id = $person_a AND assignee.id = $person_b)
    OR (reporter.id = $person_b AND assignee.id = $person_a))
WITH
  CASE WHEN elementId(reporter) < elementId(assignee) THEN reporter ELSE assignee END AS p1,
  CASE WHEN elementId(reporter) < elementId(assignee) THEN assignee ELSE reporter END AS p2,
  work, reporter, assignee
WHERE (p1.id = $person_a AND p2.id = $person_b)
   OR (p1.id = $person_b AND p2.id = $person_a)
RETURN p1, p2, 'reporter_assignee' AS layer,
       count(work) AS evidence_count,
       collect(DISTINCT {
         kind: 'Issue',
         wba_id: work.id,
         label: coalesce(work._display_name, work.id),
         url: work.url,
         roles: [{person: reporter.id, role: 'reporter'},
                 {person: assignee.id, role: 'assignee'}]
       })[0..$artifact_limit] AS artifacts,
       count(DISTINCT work) AS artifacts_total

UNION ALL

// 2. GitHub PR Reviews
MATCH (reviewer:Person)<-[:REVIEWED_BY|REQUESTED_REVIEWER]-(pr:PullRequest)-[:CREATED_BY]->(author:Person)
WHERE $include_pr_reviews
  AND elementId(reviewer) <> elementId(author)
  AND pr.created_at >= datetime() - duration({days: $lookback_days})
  AND ((reviewer.id = $person_a AND author.id = $person_b)
    OR (reviewer.id = $person_b AND author.id = $person_a))
WITH
  CASE WHEN elementId(reviewer) < elementId(author) THEN reviewer ELSE author END AS p1,
  CASE WHEN elementId(reviewer) < elementId(author) THEN author ELSE reviewer END AS p2,
  pr, reviewer, author
WHERE (p1.id = $person_a AND p2.id = $person_b)
   OR (p1.id = $person_b AND p2.id = $person_a)
RETURN p1, p2, 'pr_reviews' AS layer,
       count(pr) AS evidence_count,
       collect(DISTINCT {
         kind: 'PullRequest',
         wba_id: pr.id,
         label: coalesce(pr._display_name, pr.id),
         url: pr.url,
         roles: [{person: reviewer.id, role: 'reviewer'},
                 {person: author.id, role: 'author'}]
       })[0..$artifact_limit] AS artifacts,
       count(DISTINCT pr) AS artifacts_total

UNION ALL

// 3. Shared Commits on same File
MATCH (dev1:Person)<-[:CREATED_BY]-(c1:Commit)-[:MODIFIES]->(f:File)<-[:MODIFIES]-(c2:Commit)-[:CREATED_BY]->(dev2:Person)
WHERE $include_shared_file_commits
  AND elementId(dev1) <> elementId(dev2)
  AND c1.created_at >= datetime() - duration({days: $lookback_days})
  AND c2.created_at >= datetime() - duration({days: $lookback_days})
  AND NOT any(suffix IN $excluded_file_suffixes WHERE f.name ENDS WITH suffix)
  AND ((dev1.id = $person_a AND dev2.id = $person_b)
    OR (dev1.id = $person_b AND dev2.id = $person_a))
WITH CASE WHEN elementId(dev1) < elementId(dev2) THEN dev1 ELSE dev2 END AS p1,
     CASE WHEN elementId(dev1) < elementId(dev2) THEN dev2 ELSE dev1 END AS p2, f
WHERE (p1.id = $person_a AND p2.id = $person_b)
   OR (p1.id = $person_b AND p2.id = $person_a)
RETURN p1, p2, 'shared_file_commits' AS layer,
       count(DISTINCT f) AS evidence_count,
       collect(DISTINCT {
         kind: 'File',
         wba_id: f.id,
         label: coalesce(f._display_name, f.id),
         url: f.url
       })[0..$artifact_limit] AS artifacts,
       count(DISTINCT f) AS artifacts_total

UNION ALL

// 4. Sprint Co-workers
MATCH (dev1:Person)-[:ASSIGNED_TO]-(i1:Issue)-[:IN_SPRINT]->(s:Sprint)<-[:IN_SPRINT]-(i2:Issue)-[:ASSIGNED_TO]-(dev2:Person)
WHERE $include_sprint_coworkers
  AND elementId(dev1) < elementId(dev2)
  AND i1.created_at >= datetime() - duration({days: $lookback_days})
  AND i2.created_at >= datetime() - duration({days: $lookback_days})
  AND ((dev1.id = $person_a AND dev2.id = $person_b)
    OR (dev1.id = $person_b AND dev2.id = $person_a))
WITH dev1 AS p1, dev2 AS p2, s
WHERE (p1.id = $person_a AND p2.id = $person_b)
   OR (p1.id = $person_b AND p2.id = $person_a)
RETURN p1, p2, 'sprint_coworkers' AS layer,
       count(DISTINCT s) AS evidence_count,
       collect(DISTINCT {
         kind: 'Sprint',
         wba_id: s.id,
         label: coalesce(s._display_name, s.id),
         url: s.url
       })[0..$artifact_limit] AS artifacts,
       count(DISTINCT s) AS artifacts_total

UNION ALL

// 5. Explicit Review Requests
MATCH (reviewer:Person)<-[:REQUESTED_REVIEWER]-(pr:PullRequest)-[:CREATED_BY]->(author:Person)
WHERE $include_explicit_review_requests
  AND elementId(reviewer) <> elementId(author)
  AND pr.created_at >= datetime() - duration({days: $lookback_days})
  AND ((reviewer.id = $person_a AND author.id = $person_b)
    OR (reviewer.id = $person_b AND author.id = $person_a))
WITH CASE WHEN elementId(reviewer) < elementId(author) THEN reviewer ELSE author END AS p1,
     CASE WHEN elementId(reviewer) < elementId(author) THEN author ELSE reviewer END AS p2, pr,
     reviewer, author
WHERE (p1.id = $person_a AND p2.id = $person_b)
   OR (p1.id = $person_b AND p2.id = $person_a)
RETURN p1, p2, 'explicit_review_requests' AS layer,
       count(pr) AS evidence_count,
       collect(DISTINCT {
         kind: 'PullRequest',
         wba_id: pr.id,
         label: coalesce(pr._display_name, pr.id),
         url: pr.url,
         roles: [{person: reviewer.id, role: 'reviewer'},
                 {person: author.id, role: 'author'}]
       })[0..$artifact_limit] AS artifacts,
       count(DISTINCT pr) AS artifacts_total

UNION ALL

// 6. Epic Overlap
MATCH (dev1:Person)-[:ASSIGNED_TO]-(i1:Issue)-[:PART_OF]-(e:Epic)-[:PART_OF]-(i2:Issue)-[:ASSIGNED_TO]-(dev2:Person)
WHERE $include_epic_overlap
  AND elementId(dev1) < elementId(dev2)
  AND i1.created_at >= datetime() - duration({days: $lookback_days})
  AND i2.created_at >= datetime() - duration({days: $lookback_days})
  AND ((dev1.id = $person_a AND dev2.id = $person_b)
    OR (dev1.id = $person_b AND dev2.id = $person_a))
WITH dev1 AS p1, dev2 AS p2, e
WHERE (p1.id = $person_a AND p2.id = $person_b)
   OR (p1.id = $person_b AND p2.id = $person_a)
RETURN p1, p2, 'epic_overlap' AS layer,
       count(DISTINCT e) AS evidence_count,
       collect(DISTINCT {
         kind: 'Epic',
         wba_id: e.id,
         label: coalesce(e._display_name, e.id),
         url: e.url
       })[0..$artifact_limit] AS artifacts,
       count(DISTINCT e) AS artifacts_total

UNION ALL

// 7. Confluence Co-authorship
MATCH (p1:Person)-[:CREATED|MODIFIED]->(doc)<-[:CREATED|MODIFIED]-(p2:Person)
WHERE $include_confluence_co_authorship
  AND (doc:Page OR doc:Blogpost)
  AND elementId(p1) < elementId(p2)
  AND doc.last_updated_at >= datetime() - duration({days: $lookback_days})
  AND ((p1.id = $person_a AND p2.id = $person_b)
    OR (p1.id = $person_b AND p2.id = $person_a))
WITH p1, p2, doc
WHERE (p1.id = $person_a AND p2.id = $person_b)
   OR (p1.id = $person_b AND p2.id = $person_a)
RETURN p1, p2, 'confluence_co_authorship' AS layer,
       count(DISTINCT doc) AS evidence_count,
       collect(DISTINCT {
         kind: CASE WHEN doc:Page THEN 'Page' ELSE 'Blogpost' END,
         wba_id: doc.id,
         label: coalesce(doc._display_name, doc.id),
         url: doc.url
       })[0..$artifact_limit] AS artifacts,
       count(DISTINCT doc) AS artifacts_total

UNION ALL

// 8. Confluence Comment Engagement
MATCH (commenter:Person)-[:COMMENTED_ON]->(doc)<-[:CREATED|MODIFIED]-(author:Person)
WHERE $include_confluence_comment_engagement
  AND (doc:Page OR doc:Blogpost)
  AND elementId(commenter) <> elementId(author)
  AND doc.last_updated_at >= datetime() - duration({days: $lookback_days})
  AND ((commenter.id = $person_a AND author.id = $person_b)
    OR (commenter.id = $person_b AND author.id = $person_a))
WITH
  CASE WHEN elementId(commenter) < elementId(author) THEN commenter ELSE author END AS p1,
  CASE WHEN elementId(commenter) < elementId(author) THEN author ELSE commenter END AS p2,
  doc, commenter, author
WHERE (p1.id = $person_a AND p2.id = $person_b)
   OR (p1.id = $person_b AND p2.id = $person_a)
RETURN p1, p2, 'confluence_comment_engagement' AS layer,
       count(DISTINCT doc) AS evidence_count,
       collect(DISTINCT {
         kind: CASE WHEN doc:Page THEN 'Page' ELSE 'Blogpost' END,
         wba_id: doc.id,
         label: coalesce(doc._display_name, doc.id),
         url: doc.url,
         roles: [{person: commenter.id, role: 'commenter'},
                 {person: author.id, role: 'author'}]
       })[0..$artifact_limit] AS artifacts,
       count(DISTINCT doc) AS artifacts_total

UNION ALL

// 9. Confluence Co-commenters
MATCH (p1:Person)-[:COMMENTED_ON]->(doc)<-[:COMMENTED_ON]-(p2:Person)
WHERE $include_confluence_co_commenters
  AND (doc:Page OR doc:Blogpost)
  AND elementId(p1) < elementId(p2)
  AND doc.last_updated_at >= datetime() - duration({days: $lookback_days})
  AND ((p1.id = $person_a AND p2.id = $person_b)
    OR (p1.id = $person_b AND p2.id = $person_a))
WITH p1, p2, doc
WHERE (p1.id = $person_a AND p2.id = $person_b)
   OR (p1.id = $person_b AND p2.id = $person_a)
RETURN p1, p2, 'confluence_co_commenters' AS layer,
       count(DISTINCT doc) AS evidence_count,
       collect(DISTINCT {
         kind: CASE WHEN doc:Page THEN 'Page' ELSE 'Blogpost' END,
         wba_id: doc.id,
         label: coalesce(doc._display_name, doc.id),
         url: doc.url
       })[0..$artifact_limit] AS artifacts,
       count(DISTINCT doc) AS artifacts_total

UNION ALL

// 10. Confluence Mentions
MATCH (author:Person)-[:CREATED|MODIFIED]->(doc)-[:MENTIONS]->(mentioned:Person)
WHERE $include_confluence_mentions
  AND (doc:Page OR doc:Blogpost)
  AND elementId(author) <> elementId(mentioned)
  AND doc.last_updated_at >= datetime() - duration({days: $lookback_days})
  AND ((author.id = $person_a AND mentioned.id = $person_b)
    OR (author.id = $person_b AND mentioned.id = $person_a))
WITH
  CASE WHEN elementId(author) < elementId(mentioned) THEN author ELSE mentioned END AS p1,
  CASE WHEN elementId(author) < elementId(mentioned) THEN mentioned ELSE author END AS p2,
  doc, author, mentioned
WHERE (p1.id = $person_a AND p2.id = $person_b)
   OR (p1.id = $person_b AND p2.id = $person_a)
RETURN p1, p2, 'confluence_mentions' AS layer,
       count(DISTINCT doc) AS evidence_count,
       collect(DISTINCT {
         kind: CASE WHEN doc:Page THEN 'Page' ELSE 'Blogpost' END,
         wba_id: doc.id,
         label: coalesce(doc._display_name, doc.id),
         url: doc.url,
         roles: [{person: author.id, role: 'author'},
                 {person: mentioned.id, role: 'mentioned'}]
       })[0..$artifact_limit] AS artifacts,
       count(DISTINCT doc) AS artifacts_total

UNION ALL

// 11. GitHub PR Comment Engagement
MATCH (commenter:Person)-[:COMMENTED_ON]->(pr:PullRequest)-[:CREATED_BY]->(author:Person)
WHERE $include_github_pr_comment_engagement
  AND elementId(commenter) <> elementId(author)
  AND pr.created_at >= datetime() - duration({days: $lookback_days})
  AND ((commenter.id = $person_a AND author.id = $person_b)
    OR (commenter.id = $person_b AND author.id = $person_a))
WITH
  CASE WHEN elementId(commenter) < elementId(author) THEN commenter ELSE author END AS p1,
  CASE WHEN elementId(commenter) < elementId(author) THEN author ELSE commenter END AS p2,
  pr, commenter, author
WHERE (p1.id = $person_a AND p2.id = $person_b)
   OR (p1.id = $person_b AND p2.id = $person_a)
RETURN p1, p2, 'github_pr_comment_engagement' AS layer,
       count(DISTINCT pr) AS evidence_count,
       collect(DISTINCT {
         kind: 'PullRequest',
         wba_id: pr.id,
         label: coalesce(pr._display_name, pr.id),
         url: pr.url,
         roles: [{person: commenter.id, role: 'commenter'},
                 {person: author.id, role: 'author'}]
       })[0..$artifact_limit] AS artifacts,
       count(DISTINCT pr) AS artifacts_total

UNION ALL

// 12. GitHub PR Co-commenters
MATCH (p1:Person)-[:COMMENTED_ON]->(pr:PullRequest)<-[:COMMENTED_ON]-(p2:Person)
WHERE $include_github_pr_co_commenters
  AND elementId(p1) < elementId(p2)
  AND pr.created_at >= datetime() - duration({days: $lookback_days})
  AND ((p1.id = $person_a AND p2.id = $person_b)
    OR (p1.id = $person_b AND p2.id = $person_a))
WITH p1, p2, pr
WHERE (p1.id = $person_a AND p2.id = $person_b)
   OR (p1.id = $person_b AND p2.id = $person_a)
RETURN p1, p2, 'github_pr_co_commenters' AS layer,
       count(DISTINCT pr) AS evidence_count,
       collect(DISTINCT {
         kind: 'PullRequest',
         wba_id: pr.id,
         label: coalesce(pr._display_name, pr.id),
         url: pr.url
       })[0..$artifact_limit] AS artifacts,
       count(DISTINCT pr) AS artifacts_total

UNION ALL

// 13. GitHub Issue Comment Engagement
MATCH (commenter:Person)-[:COMMENTED_ON]->(issue:Issue)-[:REPORTED_BY]->(author:Person)
WHERE $include_github_issue_comment_engagement
  AND issue.id STARTS WITH 'github::Issue::'
  AND elementId(commenter) <> elementId(author)
  AND issue.created_at >= datetime() - duration({days: $lookback_days})
  AND ((commenter.id = $person_a AND author.id = $person_b)
    OR (commenter.id = $person_b AND author.id = $person_a))
WITH
  CASE WHEN elementId(commenter) < elementId(author) THEN commenter ELSE author END AS p1,
  CASE WHEN elementId(commenter) < elementId(author) THEN author ELSE commenter END AS p2,
  issue, commenter, author
WHERE (p1.id = $person_a AND p2.id = $person_b)
   OR (p1.id = $person_b AND p2.id = $person_a)
RETURN p1, p2, 'github_issue_comment_engagement' AS layer,
       count(DISTINCT issue) AS evidence_count,
       collect(DISTINCT {
         kind: 'Issue',
         wba_id: issue.id,
         label: coalesce(issue._display_name, issue.id),
         url: issue.url,
         roles: [{person: commenter.id, role: 'commenter'},
                 {person: author.id, role: 'author'}]
       })[0..$artifact_limit] AS artifacts,
       count(DISTINCT issue) AS artifacts_total

UNION ALL

// 14. GitHub Issue Co-commenters
MATCH (p1:Person)-[:COMMENTED_ON]->(issue:Issue)<-[:COMMENTED_ON]-(p2:Person)
WHERE $include_github_issue_co_commenters
  AND issue.id STARTS WITH 'github::Issue::'
  AND elementId(p1) < elementId(p2)
  AND issue.created_at >= datetime() - duration({days: $lookback_days})
  AND ((p1.id = $person_a AND p2.id = $person_b)
    OR (p1.id = $person_b AND p2.id = $person_a))
WITH p1, p2, issue
WHERE (p1.id = $person_a AND p2.id = $person_b)
   OR (p1.id = $person_b AND p2.id = $person_a)
RETURN p1, p2, 'github_issue_co_commenters' AS layer,
       count(DISTINCT issue) AS evidence_count,
       collect(DISTINCT {
         kind: 'Issue',
         wba_id: issue.id,
         label: coalesce(issue._display_name, issue.id),
         url: issue.url
       })[0..$artifact_limit] AS artifacts,
       count(DISTINCT issue) AS artifacts_total

UNION ALL

// 15. Jira Issue Comment Engagement
MATCH (commenter:Person)-[:COMMENTED_ON]->(issue:Issue)-[:REPORTED_BY]->(author:Person)
WHERE $include_jira_issue_comment_engagement
  AND issue.id STARTS WITH 'jira::Issue::'
  AND elementId(commenter) <> elementId(author)
  AND issue.created_at >= datetime() - duration({days: $lookback_days})
  AND ((commenter.id = $person_a AND author.id = $person_b)
    OR (commenter.id = $person_b AND author.id = $person_a))
WITH
  CASE WHEN elementId(commenter) < elementId(author) THEN commenter ELSE author END AS p1,
  CASE WHEN elementId(commenter) < elementId(author) THEN author ELSE commenter END AS p2,
  issue, commenter, author
WHERE (p1.id = $person_a AND p2.id = $person_b)
   OR (p1.id = $person_b AND p2.id = $person_a)
RETURN p1, p2, 'jira_issue_comment_engagement' AS layer,
       count(DISTINCT issue) AS evidence_count,
       collect(DISTINCT {
         kind: 'Issue',
         wba_id: issue.id,
         label: coalesce(issue._display_name, issue.id),
         url: issue.url,
         roles: [{person: commenter.id, role: 'commenter'},
                 {person: author.id, role: 'author'}]
       })[0..$artifact_limit] AS artifacts,
       count(DISTINCT issue) AS artifacts_total

UNION ALL

// 16. Jira Issue Co-commenters
MATCH (p1:Person)-[:COMMENTED_ON]->(issue:Issue)<-[:COMMENTED_ON]-(p2:Person)
WHERE $include_jira_issue_co_commenters
  AND issue.id STARTS WITH 'jira::Issue::'
  AND elementId(p1) < elementId(p2)
  AND issue.created_at >= datetime() - duration({days: $lookback_days})
  AND ((p1.id = $person_a AND p2.id = $person_b)
    OR (p1.id = $person_b AND p2.id = $person_a))
WITH p1, p2, issue
WHERE (p1.id = $person_a AND p2.id = $person_b)
   OR (p1.id = $person_b AND p2.id = $person_a)
RETURN p1, p2, 'jira_issue_co_commenters' AS layer,
       count(DISTINCT issue) AS evidence_count,
       collect(DISTINCT {
         kind: 'Issue',
         wba_id: issue.id,
         label: coalesce(issue._display_name, issue.id),
         url: issue.url
       })[0..$artifact_limit] AS artifacts,
       count(DISTINCT issue) AS artifacts_total

UNION ALL

// 17. Jira Epic/Initiative Comment Engagement
MATCH (commenter:Person)-[:COMMENTED_ON]->(entity)-[:REPORTED_BY]->(author:Person)
WHERE $include_jira_epic_initiative_comment_engagement
  AND (entity:Epic OR entity:Initiative)
  AND entity.id STARTS WITH 'jira::'
  AND elementId(commenter) <> elementId(author)
  AND entity.created_at >= datetime() - duration({days: $lookback_days})
  AND ((commenter.id = $person_a AND author.id = $person_b)
    OR (commenter.id = $person_b AND author.id = $person_a))
WITH
  CASE WHEN elementId(commenter) < elementId(author) THEN commenter ELSE author END AS p1,
  CASE WHEN elementId(commenter) < elementId(author) THEN author ELSE commenter END AS p2,
  entity, commenter, author
WHERE (p1.id = $person_a AND p2.id = $person_b)
   OR (p1.id = $person_b AND p2.id = $person_a)
RETURN p1, p2, 'jira_epic_initiative_comment_engagement' AS layer,
       count(DISTINCT entity) AS evidence_count,
       collect(DISTINCT {
         kind: CASE WHEN entity:Epic THEN 'Epic' ELSE 'Initiative' END,
         wba_id: entity.id,
         label: coalesce(entity._display_name, entity.id),
         url: entity.url,
         roles: [{person: commenter.id, role: 'commenter'},
                 {person: author.id, role: 'author'}]
       })[0..$artifact_limit] AS artifacts,
       count(DISTINCT entity) AS artifacts_total

UNION ALL

// 18. Jira Epic/Initiative Co-commenters
MATCH (p1:Person)-[:COMMENTED_ON]->(entity)<-[:COMMENTED_ON]-(p2:Person)
WHERE $include_jira_epic_initiative_co_commenters
  AND (entity:Epic OR entity:Initiative)
  AND entity.id STARTS WITH 'jira::'
  AND elementId(p1) < elementId(p2)
  AND entity.created_at >= datetime() - duration({days: $lookback_days})
  AND ((p1.id = $person_a AND p2.id = $person_b)
    OR (p1.id = $person_b AND p2.id = $person_a))
WITH p1, p2, entity
WHERE (p1.id = $person_a AND p2.id = $person_b)
   OR (p1.id = $person_b AND p2.id = $person_a)
RETURN p1, p2, 'jira_epic_initiative_co_commenters' AS layer,
       count(DISTINCT entity) AS evidence_count,
       collect(DISTINCT {
         kind: CASE WHEN entity:Epic THEN 'Epic' ELSE 'Initiative' END,
         wba_id: entity.id,
         label: coalesce(entity._display_name, entity.id),
         url: entity.url
       })[0..$artifact_limit] AS artifacts,
       count(DISTINCT entity) AS artifacts_total
