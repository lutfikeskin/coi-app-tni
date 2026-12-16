"""The classifier's closed questions, the counterpart of ``CLASSIFY_POLICY_PROMPT``."""

from policyextract.providers.base import ChoiceQuestion

# The option ids are the document_type and policy_type values of CLASSIFICATION_SCHEMA.
# The model never sees the question keys, so each question stands on its own.
CLASSIFICATION_QUESTIONS = {
    "document_type": ChoiceQuestion(
        instructions="What type of insurance document is this?",
        options={
            "declarations_page": (
                "Policy declarations: policy number, named insured, policy period and a "
                "schedule of bought coverages. Includes a bound insurance binder and an "
                "amended or updated declarations page, even when it is marked Endorsement."
            ),
            "renewal_declarations": (
                "Declarations page that says explicitly it renews the policy (Renewal "
                "Declarations, renewal policy)."
            ),
            "certificate_of_insurance": (
                "ACORD certificate of insurance, or a document with a Certificate Holder "
                "box issued as a matter of information only."
            ),
            "memorandum": "Document titled Memorandum of Insurance.",
            "quote": (
                "Quote, proposal or indication: coverage is offered, not bound (for "
                "example 'this is not a binder')."
            ),
            "application": (
                "Insurance application filled in by or for an applicant, with underwriting "
                "questions or applicant signature blocks."
            ),
            "endorsement": (
                "Change-only endorsement or amendment form, without a complete schedule of "
                "coverages."
            ),
            "unknown": "None of the other descriptions fits this document.",
        },
    ),
    "policy_type": ChoiceQuestion(
        instructions=(
            "Which kind of insurance policy is this document primarily about? Judge by the "
            "base policy, not by its endorsements."
        ),
        options={
            "personal_auto": "Personal or private passenger automobile policy.",
            "commercial_auto": (
                "Commercial, business or truckers automobile policy, including non-trucking "
                "liability and auto liability with a cargo endorsement."
            ),
            "general_liability": "Commercial general liability policy.",
            "bop": "Businessowners policy (BOP).",
            "commercial_package": (
                "Package policy with at least two of general liability, property and auto."
            ),
            "umbrella": "Umbrella or excess liability policy.",
            "motor_truck_cargo": (
                "Dedicated motor truck cargo policy without auto liability or physical "
                "damage as the main coverage."
            ),
            "unknown": "The document does not show which kind of policy it is about.",
        },
    ),
}
