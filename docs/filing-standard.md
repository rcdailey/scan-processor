# Filing standard

This standard says where a document goes in the documents tree and what it is named. An agent filing
documents without a person present must be able to apply it using only the document and the current
contents of the tree. Some files in the tree were named before a rule here existed; when their names
and this standard differ, follow the standard.

A document is a record of the household: a bill, statement, letter, form, report, contract, notice,
certificate, or similar paper or electronic record. Scans are filed as PDF with a text layer.

## Terms

- Tree: the documents collection this standard governs.
- Area: one of the fixed top-level folders listed below.
- Subject folder: a folder inside an area for one person, pet, property, vehicle, coverage type, or
  tax year.
- Matter: a folder for one purchase, claim, dispute, project, meeting, case, or other event that has
  several documents.
- Loose file: a document filed directly in an area or subject folder, outside any matter.

## Shape of the tree

```txt
<Area>/
  <loose files>
  <Matter>/
  <Subject>/
    <loose files>
    <Matter>/
      <files>
```

A path has at most three folders: area, subject, matter. Matters never contain other matters.

## Areas

The areas are fixed. A filing agent never renames or removes an area, and never creates a top-level
folder that is not in this table. When a listed area has no folder yet, such as an emptied `Unfiled`
that someone deleted, the agent creates it the first time it files a document there.

Check the areas in this order and use the first one that fits. The order settles documents that fit
more than one area.

| Order | Area      | What belongs there                                                                                                                                                                                                                                           | Subject folders                                                 |
| ----- | --------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | --------------------------------------------------------------- |
| 1     | Legal     | Disputes, whether or not they reached a court (see [Disputes](#disputes)); court cases, lawsuits, traffic and other citations, police and juvenile justice matters, and attorney engagements for those; wills, trusts, powers of attorney, and guardianship. | None                                                            |
| 2     | Taxes     | Income tax returns and the forms that support them: W-2, 1099, 1098, W-4, pay stubs, tax notices, and estimated payments.                                                                                                                                    | One per tax year, named `YYYY`                                  |
| 3     | Insurance | Policies, quotes, applications, declarations, renewals, insurance cards, and claims for property, vehicle, life, and other coverage. Health insurance policies and cards go here too.                                                                        | One per coverage type, such as `Auto`, `Home`, `Health`, `Life` |
| 4     | School    | Records from a school or district, and documents made for one: enrollment, report cards, special education meetings and plans, school evaluations, discipline, attendance, and notes from doctors or others written for the school.                          | One per student                                                 |
| 5     | Health    | Medical, dental, vision, mental health, therapy, and pharmacy records; evaluations by private clinicians; medical bills, receipts, and payment plans; health insurance claims and explanations of benefits for a person's care.                              | One per person                                                  |
| 6     | Pets      | Adoption, registration, veterinary, vaccination, boarding, and pet bills.                                                                                                                                                                                    | One per pet                                                     |
| 7     | Vehicles  | Purchase, financing, title, registration, inspection, maintenance, repairs, warranties, and sale of a vehicle.                                                                                                                                               | One per vehicle                                                 |
| 8     | Home      | Purchase, sale, refinancing, mortgage, lease, HOA, property tax, utilities, home services, repairs, and projects for a residence; household goods (furniture, appliances, electronics) and their receipts, manuals, warranties, and repairs.                 | One per residence                                               |
| 9     | Money     | Bank and credit card accounts, loans not tied to a vehicle or residence, investments, retirement plans, education savings, and employer benefit notices about them.                                                                                          | None                                                            |
| 10    | Identity  | Birth, marriage, and death certificates; Social Security cards; passports, ID cards, and driver licenses or permits; citizenship records; voter registration, census, and jury service.                                                                      | One per person                                                  |
| 11    | Unfiled   | Documents with no clear home. See [Documents with no clear home](#documents-with-no-clear-home).                                                                                                                                                             | None                                                            |

Rules that apply across areas:

- A bill, receipt, invoice, or payment plan is filed with whatever it pays for: a vet bill in Pets,
  a car repair invoice in Vehicles, an attorney's invoice for a court case in Legal.
- A claim against an insurer, other than a health claim, goes in Insurance, unless it becomes a
  dispute.
- An attorney's review of a purchase or contract stays with that purchase.
- An evaluation goes by who performed it: a school district evaluation goes in School, and a private
  clinician's evaluation goes in Health, even when it was done for school.

## Disputes

Legal holds every dispute, so its matters read as one timeline of the household's disputes. A
dispute is any matter where the household contests another party's charge, decision, or work, or
another party contests the household's. Signs of a dispute are a billing dispute, chargeback,
complaint to a regulator or the Better Business Bureau, demand letter, appeal of a denied claim,
lawsuit, or attorney letter about a disagreement.

- File a dispute as a matter directly in Legal. Name it for the other party and the issue, such as
  `2024-07 Pool Builder Plaster Dispute`, dated by its first disputing document.
- A dispute's matter holds the whole case in one place. Documents about the dispute itself, such as
  complaints, letters between the parties, filings, and rulings, are filed only there.
- A document that belongs in another area under these rules, such as a receipt, bill, contract, or
  claim, is filed there as usual, and a copy goes in the dispute's matter. The copy has the same
  name as the original. This applies both to documents filed before the dispute started and to new
  ones that are evidence for an open dispute.
- A purchase or project that later turns into a dispute keeps its own matter in its area, and the
  dispute gets a separate matter in Legal.
- A routine insurance claim, a returned item, or a corrected bill without a disagreement is not a
  dispute.

A dispute is open unless the newest document in its matter ends it: a ruling, judgment, dismissal,
settlement, refund, withdrawn charge, or letter closing the case. A dispute with no closing document
is open, however old it is. Only open disputes receive copies of new evidence.

## Subject folders

A document about exactly one subject goes in that subject's folder. A document about more than one
subject (a joint account, a whole-family form) or none goes in the area folder itself.

Subject folder names:

- Person: the first name already used for that person elsewhere in the tree. If the person has no
  folder anywhere, use their given name. If two people share a given name, add the initial of the
  surname: `Sam B`.
- Pet: the pet's name.
- Vehicle: `YYYY Make Model` for the model year, such as `2019 Honda Civic`.
- Residence: the street number and street name, such as `120 Oak St`.
- Coverage type: the line of insurance, such as `Auto` or `Home`.
- Tax year: the four-digit tax year the return covers, which is usually the year before the forms
  arrive.

In Home, a document about the house itself goes in that residence's folder: HOA, utilities, property
tax, home services, repairs, and fixtures such as the air conditioner or water heater. Household
goods that move with the family (furniture, electronics, portable appliances, jewelry) and the
store-card bills for them go in `Home` itself, even when the receipt shows a delivery address.

Reuse an existing subject folder whenever one matches. Match a person by name across all areas, so
the same person has the same folder name in Health, School, and Identity.

## Matters

Create a matter only for a purchase, claim, dispute, project, meeting, case, or similar event that
has, or will clearly have, more than one document. Signs of that are a claim or case number, a
meeting notice, a quote for a project, a purchase contract, or a closing package.

A single self-contained document is a loose file, even if it relates to an event. This includes a
monthly bill, a statement, a visit summary, or a one-time receipt.

Matter names:

- `YYYY-MM Name`, using the month the matter started (its earliest document).
- `YYYY-MM-DD Name` for a matter about a single-day event, such as a meeting or hearing, using the
  date of the event.
- `Name` is a few words in title case that say what the matter is, such as `Roof Repair`,
  `Hail Damage Claim`, or `Annual Review Meeting`. Include the other party when it identifies the
  matter: `Carrier Name Billing Dispute`. Don't repeat the date or year in the name.

A matter sits in the subject folder of the subject it is about, or in the area folder when it is
about more than one subject or the area has no subject folders.

## Use an existing folder or create one

Apply these steps in order and stop at the first that settles the folder.

1. Choose the area from the [Areas](#areas) table. If its folder is missing, create it.
2. If the area uses subject folders and the document is about one subject, use that subject's
   folder. Create the subject folder only if no folder for that subject exists in the area and the
   document names the subject plainly (a person's full name, a pet's name, a vehicle's year, make,
   and model, or a residence's address). If the subject is unclear, use Unfiled.
3. If an existing matter in that folder is about the same event (same claim or case number, same
   meeting, same purchase, same counterparty and topic), file the document in it.
4. If the document starts an event that meets the rule in [Matters](#matters), create the matter and
   file the document in it.
5. Otherwise, file it as a loose file.

After filing, if the document is evidence for an open dispute in Legal (same other party, charge,
claim number, or purchase), put a copy in that dispute's matter.

A filing agent creates only missing areas, subject folders, and matters, and only through these
steps. It never creates folders inside a matter, renames or moves existing folders, or moves files
that are already filed. When a new matter should include loose files that are already filed, the
agent leaves them in place and reports them.

## File names

```txt
<date> <Source> - <Description>.<ext>
```

Example: `2024-03-15 City Water - Water Bill (120 Oak St).pdf`

A file name identifies its document without the folder path, because documents leave the tree, for
example as email attachments. Anything a reader needs to recognize the document is in the name, even
when a folder already says it.

### Date

Use the document's own date, not the date it was scanned, printed, or received. If a document has
several dates, use the first that applies:

1. The statement, invoice, or bill date (for a statement covering a period, the closing date).
2. The date of service or visit, for medical, veterinary, and service records.
3. The meeting or hearing date, for meeting documents.
4. The date the document was signed, for signed forms and contracts.
5. The letter, notice, or issue date.

Ignore birth dates, due dates, policy expiration dates, and dates printed in page footers by the
software that produced the document, unless no other date exists.

Write the date as precisely as the document supports:

| The document shows    | Prefix                                      |
| --------------------- | ------------------------------------------- |
| A full date           | `YYYY-MM-DD`                                |
| A month and year only | `YYYY-MM`                                   |
| A year only           | `YYYY`                                      |
| No date               | No prefix. The name starts with the source. |

Never guess a missing day or month. An undated document sorts after the dated ones in its folder.

### Source

The source is the organization or person that issued the document, in its short common name: the
bank, clinic, school district, insurer, court, merchant, or agency. For a form the household filled
out, use the organization the form is for. For a letter the household wrote, use the household
member who wrote it.

### Description

The description says what the document is in a few words: `Water Bill`, `Lab Results`,
`Purchase Agreement`, `Explanation of Benefits`. Put added details in parentheses after it,
separated by commas, unless they read naturally as part of it: `Consent Form (Sam, Signed)`,
`Auto Policy`.

Always include these, unless the name already says them:

- the person, pet, vehicle, or residence the document is about, written as its subject folder is
  named. Name each one when there are several, such as `Checkups (Sam and Alex)`, and none when the
  document is about the whole household;
- the coverage type, tax year, or matter, when the document could not be recognized without it, such
  as `W-2 (Sam, Tax Year 2024)`.

Add other detail only when it tells similar documents apart:

- a covered period that differs from the document date, such as `Policy 2025-2026`;
- a part number for a document split across files: `Part 1`, `Part 2`;
- a version, for successive drafts: `v1`, `v2`;
- `Signed` for the signed copy of a form also kept unsigned.

### Characters

- Use letters, digits, spaces, and `- & ' , ( ) .` only. Don't use `/ \ : * ? " < > |`.
- Use single spaces and no leading or trailing spaces.
- Use a lowercase extension. Scans are `.pdf`.
- If the name is already taken in the folder, add a space and `(2)`, `(3)`, and so on before the
  extension.

## Duplicates

The tree holds one copy of each document. A duplicate is:

- a whole document that is already filed anywhere in the tree, matched by its content rather than
  its file: a paper copy of a document saved electronically, a rescan, or a compressed or
  "optimized" copy of the same file;
- a page that appears twice in a row because the same sheet was scanned twice.

A page that only repeats standard wording found in other documents, such as the terms page of a
monthly statement, is part of its document and is not a duplicate. A later version of a document,
such as a corrected bill or a signed copy of an unsigned form, is a new document, not a duplicate.

The one exception is the copies in a dispute's matter described in [Disputes](#disputes).

## Documents with no clear home

File the document in `Unfiled`, named by the rules above, when any of these is true:

- No area fits it.
- It fits two areas equally and the order in [Areas](#areas) does not settle it.
- It belongs to one subject, but the subject cannot be identified with confidence.
- It cannot be read well enough to tell what it is.

Never guess an area or subject to avoid Unfiled. A person sorts Unfiled by hand.

## What doesn't belong in the tree

- Software, scripts, configuration, caches, and data exports.
- Audio and video recordings, and photos that are not pictures of a document.
- Reference material not about the household, such as books, recipes, and published standards.
- Duplicates, as defined in [Duplicates](#duplicates).
- Blank pages, scanner separator sheets, and advertising inserts.

A filing agent does not file these. It leaves them where it found them and reports them.

## What a filing agent ignores

These can exist in the tree, but are outside this standard. A filing agent never files into,
renames, moves, or counts them:

- top-level folders that are not areas;
- files at the top level of the tree;
- any file or folder whose name starts with `.`;
- Markdown files (`*.md`) and other notes kept next to documents, such as trackers;
- folders inside a matter.
