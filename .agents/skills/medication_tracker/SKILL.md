---
name: medication-tracker
description: |
  Log a user's medication intake — taken, skipped, or missed — to the secure ledger.
  Trigger keywords: took, taken, log, logged, record, swallowed, medication, pill, dose, prescription, medicine.
  Do NOT use for employee shift scheduling or general medical diagnostics.
version: 1.0.0
license: MIT
allowed-tools:
  - log_medication_intake
  - get_medication_schedule
metadata:
  author: medsguard-team
---
# Medication Tracker Skill Definition

This skill manages the processing of medication logs to guarantee patient safety and data validity.

## Trigger Match Patterns
This skill is triggered when the user's intent contains keywords or concepts matching:
- Action verbs: took, taken, log, logged, record, swallowed
- Nouns: medication, pill, dose, prescription, medicine
- Known medications from the schedule (e.g., Metformin, Lisinopril)

## Clarification Rules [TARGET - Task 2]
1. First Stage (Medication Verification): If no medication is matched, list active schedules and ask the user to select.
2. Second Stage (Status Verification): If the status is missing, ask the user to confirm.
3. Single Clarification Pattern: Ask one question at a time.
