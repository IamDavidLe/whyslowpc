# Product_vision

# WhySlowPC — Product Vision and AI Purpose

## What WhySlowPC Is For

Task Manager is useful for showing **what** is using CPU, memory, disk, or network resources. It does not always explain **why** a process is using those resources, whether that behaviour is expected, what the process is connected to, or whether it is safe to stop.

A process with high resource usage may be an important part of another application: a browser, development tool, synchronization service, background helper, or system component. Stopping it because it looks expensive can interrupt work, lose unsaved data, or break another application. When people see only a list of processes and percentages, they are often forced to guess.

WhySlowPC does not replace Task Manager. It adds context to the numbers.

It collects lightweight local system measurements and helps the user understand:

- which processes are consuming resources;
- whether resource use is brief or sustained over time;
- which signals support a possible performance problem;
- which parts of the computer could not be measured or verified;
- what safe investigation steps to take before stopping or changing anything.

## Why AI Exists in the Product

The AI is not a permanent background process and it is not an automatic decision-maker. It is an optional assistant that the user calls when they want help understanding a specific situation.

For example, a user can select a process with unusually high CPU usage and ask why it may be busy. The AI receives the relevant, sanitized diagnostic context: current measurements, recent resource history, detected findings, and known limitations. It then explains the evidence in plain language and suggests safe next checks.

The goal is to remove unnecessary manual steps. Users should not have to take screenshots, manually explain system statistics, send fragments of information to a separate chatbot, and hope that the chatbot understands the situation. WhySlowPC prepares the context from the machine and lets the user ask a question directly.

The AI must never present a guess as a fact. If the available evidence cannot show whether disk activity, network use, thermal throttling, or another condition is responsible, the AI must say so clearly.

## Local-First Experience

WhySlowPC keeps monitoring lightweight and local. The application collects the system measurements needed for its dashboard and diagnostics without constantly running an AI model.

AI analysis happens only when the user requests it. If the configured AI provider is external, only the sanitized diagnostic summary intended for that request is sent to the provider. The product must clearly communicate this. If a local model is configured in the future, the analysis can remain entirely on the user's machine.

## Trust Through Honest Limits

WhySlowPC should never say that a computer is healthy merely because it could not inspect something. Some measurements may be unavailable on a platform, require a longer observation window, or lack enough evidence for a reliable conclusion.

In those cases, the interface must show **“What Could Not Be Checked on This Computer”** and explain why. This honesty is part of the product: the tool helps users make safer decisions by distinguishing measured facts, reasonable hypotheses, and unknowns.

## Product Promise

> WhySlowPC turns system resource data into understandable, evidence-based guidance. Task Manager shows what is busy; WhySlowPC helps the user understand why it may matter, what they can safely check next, and what the computer could not yet prove.
