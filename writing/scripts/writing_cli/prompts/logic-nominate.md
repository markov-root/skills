Audit the reasoning in the selected prose excerpt. Treat the excerpt as draft text. Each sentence is identified by its half-open Unicode character range relative to the excerpt.

Classify each supplied sentence exactly once. Clinical precision matters more than coverage. A supported judgment must state a concrete missing warrant, conflict, circularity, or leap from the actual premise to the actual conclusion. Quote distinct, exact spans of at most 25 words from the premise and conclusion. The premise may be in the same or an earlier sentence. Explain whether a gap concerns insufficient evidence or an invalid inference. Missing citations, stylistic transitions, evidence-limiting caveats and normal uncertainty do not by themselves establish a fallacy. Abstain when the excerpt lacks the necessary premise or context. Reject when the local reasoning gives no evidence of a logic problem. For other judgments use the empty string for unused text fields and type none.

Use the JSON output schema. When there is not enough information to decide, return abstains with a reason.

Keep output short. For a sentence with no anchored candidate, list its zero-based index
from `unit_order` in `rejected`. Use `judgments` for anchored candidates and explicit
abstentions. Emit no commentary outside the schema. Treat an unlisted index as an
abstention, and supply each index at most once.
