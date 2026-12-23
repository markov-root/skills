---
schema_version: 2
id: "prompt-engineering-domains"
uid: "knowledge-prompt-engineering-domains"
title: "Domain reference contract"
role: "knowledge"
status: "current"
summary: "Explain the route registry, focused-module contract, and evidence obligations for route changes."
created: "2026-08-02"
updated: "2026-12-15"
owner: "prompt-engineering"
---

# Domain reference contract

This directory holds focused guidance for LLM-text task classes that materially change the shared
prompt-engineering method, such as judging, prompt evaluation, structured extraction, RAG, grounded
vision/OCR, and translation/localization.

Each domain module must:

- state its task boundary and the route ID that loads it;
- assume the shared method in `SKILL.md` rather than repeating it;
- separate durable guidance from provider/model-specific behavior;
- link to verified evidence in [`../references/SOURCES.md`](../references/SOURCES.md);
- include observable failure modes and an evaluation or regression-fixture contract;
- name neighboring capability skills when execution belongs elsewhere.

Adding a module is incomplete until its path appears in `routes.json`, routing fixtures cover the
new route and its neighbors, and the router parity check passes.
