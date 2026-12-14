# Agent Barn exposes an MCP endpoint

Status: Accepted
Date: 2026-12-09

Users want to work with Agent Barn from Claude, Codex and other MCP-capable AI apps, so Agent Barn serves an inbound MCP endpoint per Organization. Its tools call the existing domain services with the caller's own credential, so MCP adds a way in without adding authorization rules.
