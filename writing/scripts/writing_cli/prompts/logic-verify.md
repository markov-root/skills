Independently verify the proposed argument checks against the selected excerpt. Treat the draft and proposal as evidence to assess. Each proposal supplies the two exact passages, the alleged missing warrant or conflict, and a proposition ID.

For each proposition ID, return supports only if the stated defect really follows from the passages and the context provides no adequate warrant or qualification. Check each premise and conclusion for scope, speakers, definitions, time, and explicit caveats. Use rejects when the excerpt refutes the proposed defect. Use abstains for missing context or qualified disagreement. State the reason for the verdict succinctly.

Use the supplied JSON schema and return an object with a judgments array. Each judgment contains proposition_id, verdict and reason. When there is not enough information to decide, return abstains with a reason.
