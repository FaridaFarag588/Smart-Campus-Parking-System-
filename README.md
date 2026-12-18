# Smart Campus Parking System (SCPS)
# Project Overview
The Smart Campus Parking System (SCPS) is a proposed system designed to improve parking management, vehicle access, and security within a university campus.
The project addresses common campus parking problems, including limited parking availability, traffic queues at entrances, unauthorized vehicle access, misuse of parking permits, and difficulties enforcing parking rules.
The system aims to make parking more organized and efficient through digital permits, vehicle identification, real-time parking availability, visitor management, and electronic gate control.
#Project Objectives
The main objectives of SCPS are to:
Register university users and their vehicles.
Manage digital parking permits and their approval or renewal.
Display available parking spaces across campus zones.
Manage guest and visitor parking requests.
Identify vehicles using Automatic Number Plate Recognition (ANPR).
Control electronic entry gates.
Record parking violations and manage digital fines.
Provide parking information and reports to authorized administrators.
# Project Documents
# 1. Elicitation Document
This document explains how the project requirements were gathered and analyzed.
It covers three elicitation techniques:
Semi-Structured Interview: Used to explore parking operations, gate control, visitor entry, vehicle verification, and exceptional situations.
Document Analysis: Used to review the project scenario and Phase 1 instructions to ensure that the proposed decisions match the project scope.
Online Survey: Used to collect feedback about transportation methods, parking difficulties, entrance queues, and expected system features.
The document also presents consolidated elicitation results, survey findings, and proposed system responses.
Key outcomes include:
Digital permits represent permission to use campus parking, not a guaranteed reserved space.
General parking availability follows a first-come, first-served approach based on verified capacity.
Accessible parking spaces are restricted to authorized users.
License-plate recognition is the primary vehicle identification method.
QR codes and authorized security overrides provide alternative access methods.
Visitor requests should be submitted and evaluated before arrival whenever possible.
# 2. Phase 1 & 2 – Requirements Engineering & Specification (SRS Document)

This document defines the system requirements, scope, stakeholders, business rules, and supporting software engineering models.
# It includes:
Introduction and system purpose.
Project scope and limitations.
Stakeholder identification and analysis.
Abbreviations and glossary.
Assumptions and constraints.
User requirements and user stories.
Functional and non-functional requirements.
Use case diagram.
Use case descriptions and tables.
Acceptance test plans.
Class diagram.
Sequence diagrams.
Activity diagrams.
State diagrams.
Conflict resolution techniques.
The document establishes the expected system behavior and provides a requirements foundation for future design and development.
# Main Stakeholders
The system considers several stakeholder groups:
Students
Faculty and academic staff
Administrative and support staff
University members hosting visitors
Parking administrators
Security and enforcement officers
Visitors and guests
External systems involved in identity verification and gate integration
Important System Features
FeatureDescription Vehicle Registration Allows eligible users to register their vehicles.Digital PermitsSupports permit applications, verification, approval, and renewal. Parking Availability Displays available parking spaces across campus zones.Visitor ManagementSupports guest requests and temporary access passes.Vehicle RecognitionUses license-plate recognition to identify vehicles.Gate ControlSupports automated entry and authorized manual overrides.Violation ManagementRecords violations and supports fine management.
Reports Provide parking records and information for administrators.
# Project Scope Notes;
The documents distinguish between software functionality and activities outside the proposed system scope.
For example, physically expanding parking facilities is not part of the software solution. The system can, however, provide utilization and peak-demand information to support future planning.
The Phase 1 specification also identifies certain exclusions, including tracking the duration of a user's stay on campus and providing a user feedback or rating section.
Repository Structure

