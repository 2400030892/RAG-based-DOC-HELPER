# Local document Q&A evaluation

## Method

The application was evaluated on source-checked questions about existing
documents on the local Mac. The documents included academic notes, a long
microservices project handbook, two examination timetables, Word assignments,
a technical project specification, a holiday list, and a 26-page handwritten
scan.

Expected facts were taken from the original documents. Answers were checked
against those facts, with manual review of equivalent wording and dates.
After diagnosing failures, the affected questions were repeated. Earlier
receipt, hall-ticket, and rail-ticket issues were also checked for regressions.

| Evaluation set | Documents | Questions | Before relevant fixes | Verified after fixes |
| --- | ---: | ---: | ---: | ---: |
| Initial test set | 10 | 36 | 29/36 | 36/36 |
| Additional documents | 4 | 13 | 10/13 | 13/13 |

The additional documents were selected after the first round of changes.
The final column combines complete test runs with targeted reruns following
individual corrections. These results describe this selected local test set.

## Examples of corrected answers

| Question | Result after correction |
| --- | --- |
| How many general holiday entries are listed? | 13 |
| List the optional holidays with their dates. | Good Friday, 26 March 2027; Eid al-Adha, 17 May 2027 |
| How many project titles are listed? | 45 |
| Which CO number appears in the assignment heading? | CO3 |
| How many functional requirements are listed in the Word report? | 7 |
| Give the exact GET endpoint for a paid bill receipt. | `GET http://localhost:8080/bills/{billId}/receipt` |

The timetable tests also recovered multiple subjects sharing a vertically
merged date and time cell. Offline macOS OCR recovered the title and example
details from a handwritten project scan more accurately than the initial OCR.

## Changes made during evaluation

- Preserve section headings and merged values in PDF and Word tables.
- Normalize date and time formats so queries match written and numeric
  schedules.
- Answer exact counts, column lookups, numbered-list counts, and source
  identifiers with extracted data whenever there is an unambiguous match.
- Return uniquely matched HTTP request literals without altering their paths
  or parameters.
- Retain the opening pages when answering questions about a long document's
  subject.
- Add optional local Apple Vision OCR for scanned pages.

The local Qwen 2.5 3B model weights were retained. The changes improve how
document content is read, retrieved, and supplied to the model.

## Remaining limitations

Results depend on source quality, OCR accuracy, the question's specificity,
and the local language model. Unseen documents, complex graphics, or ambiguous
questions can still produce incomplete or incorrect answers. The application
provides source passages for verification.

All evaluation and answer generation ran locally. No paid AI API was used.
