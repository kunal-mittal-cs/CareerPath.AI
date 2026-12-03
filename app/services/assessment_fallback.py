
import re


def infer_fallback_role(job_description: str) -> str:
    """Infer a likely role for fallback assessment selection."""
    text = (job_description or "").lower()

    # More specific categories should be checked before broader ones.
    patterns = [
        ("Frontend Developer", [
            "frontend", "front-end", "react developer", "angular developer",
            "vue developer", "ui developer"
        ]),
        ("Full-Stack Developer", [
            "full-stack", "full stack"
        ]),
        ("Backend Developer", [
            "backend", "back-end", "server-side developer"
        ]),
        ("Machine Learning Engineer", [
            "machine learning engineer", "ml engineer", "mlops"
        ]),
        ("AI Engineer", [
            "ai engineer", "artificial intelligence", "generative ai",
            "large language model", "llm"
        ]),
        ("Data Scientist", [
            "data scientist", "predictive modeling", "statistical modeling"
        ]),
        ("Data Engineer", [
            "data engineer", "data pipeline", "data warehouse", "etl"
        ]),
        ("Data Analyst", [
            "data analyst", "power bi", "tableau", "data visualization",
            "business intelligence"
        ]),
        ("Business Analyst", [
            "business analyst", "requirements gathering", "business requirements",
            "process mapping", "user acceptance testing", "uat"
        ]),
        ("Business Development Executive", [
            "business development", "lead generation", "prospecting",
            "partnership development"
        ]),
        ("Sales", [
            "sales executive", "sales representative", "account executive",
            "sales targets", "closing deals"
        ]),
        ("Product Manager", [
            "product manager", "product roadmap", "product strategy"
        ]),
        ("QA / Test Engineer", [
            "quality assurance", "test engineer", "software testing",
            "test automation", "selenium", "playwright"
        ]),
        ("DevOps Engineer", [
            "devops", "kubernetes", "infrastructure as code", "ci/cd"
        ]),
        ("Cybersecurity", [
            "cybersecurity", "security analyst", "penetration testing",
            "incident response"
        ]),
        ("Marketing", [
            "digital marketing", "seo", "performance marketing",
            "marketing campaign"
        ]),
        ("Finance", [
            "financial analyst", "financial modeling", "accounting",
            "financial reporting"
        ]),
        ("Human Resources", [
            "human resources", "talent acquisition", "recruitment",
            "hr executive"
        ]),
        ("Software Development Engineer", [
            "software engineer", "software developer", "sde",
            "software development"
        ]),
    ]

    for role, keywords in patterns:
        if any(keyword in text for keyword in keywords):
            return role

    return "General Professional"


def _questions(items):
    """Convert compact question tuples into standard question objects."""
    return [
        {
            "question": question,
            "options": options,
            "answer_index": answer_index,
            "explanation": explanation,
        }
        for question, options, answer_index, explanation in items
    ]


GENERAL_QUESTIONS = [
    (
        "What should you do first when assigned an unclear task?",
        [
            "Start immediately without asking questions",
            "Clarify the objective and expected outcome",
            "Delegate it without context",
            "Ignore the deadline",
        ],
        1,
        "Clarifying the objective reduces ambiguity and rework.",
    ),
    (
        "How should you prioritise competing tasks?",
        [
            "Choose randomly",
            "Always do the easiest task first",
            "Consider impact, urgency, dependencies, and risk",
            "Ignore stakeholder expectations",
        ],
        2,
        "Effective prioritisation accounts for value and constraints.",
    ),
    (
        "What is the best response when a deadline is at risk?",
        [
            "Communicate the risk and propose a recovery plan",
            "Hide the problem",
            "Wait until the deadline passes",
            "Change requirements without approval",
        ],
        0,
        "Early communication allows informed decisions and trade-offs.",
    ),
    (
        "How should you validate a completed deliverable?",
        [
            "Assume it is correct",
            "Review only its appearance",
            "Skip edge cases",
            "Compare it with agreed requirements and tests",
        ],
        3,
        "Validation checks the work against the expected outcomes.",
    ),
    (
        "What is a constructive response to feedback?",
        [
            "Reject it automatically",
            "Understand the concern and evaluate the evidence",
            "Make changes without understanding them",
            "Blame another person",
        ],
        1,
        "Understanding feedback helps identify useful improvements.",
    ),
    (
        "Why document important decisions?",
        [
            "To prevent collaboration",
            "To make the process less clear",
            "To preserve the rationale and support handoffs",
            "To replace all communication",
        ],
        2,
        "Decision records preserve context and improve continuity.",
    ),
    (
        "What should you do after discovering an error?",
        [
            "Assess its impact, correct it, and communicate when needed",
            "Conceal it",
            "Delete unrelated work",
            "Assume it does not matter",
        ],
        0,
        "Responsible correction reduces downstream impact.",
    ),
    (
        "What makes a task complete?",
        [
            "The time has run out",
            "No one has asked about it",
            "The document is long",
            "The agreed acceptance criteria have been met",
        ],
        3,
        "Completion should be measured against agreed outcomes.",
    ),
    (
        "How should you handle conflicting stakeholder expectations?",
        [
            "Choose one without discussion",
            "Clarify priorities and document the agreed decision",
            "Ignore all stakeholders",
            "Change the scope silently",
        ],
        1,
        "Transparent alignment helps resolve conflicting expectations.",
    ),
    (
        "Which is the strongest way to support a professional recommendation?",
        [
            "Use an unsupported assumption",
            "Rely only on personal preference",
            "Use relevant evidence and explain the reasoning",
            "Avoid explaining the decision",
        ],
        2,
        "Evidence and reasoning make recommendations more defensible.",
    ),
]


ANALYTICS_QUESTIONS = [
    (
        "Which SQL clause filters grouped results after aggregation?",
        ["WHERE", "ORDER BY", "LIMIT", "HAVING"],
        3,
        "HAVING filters groups after aggregation.",
    ),
    (
        "What does an INNER JOIN return?",
        [
            "Only rows that match the join condition",
            "All rows from the left table",
            "All rows from both tables regardless of matches",
            "Only unmatched rows",
        ],
        0,
        "INNER JOIN returns matching records from the joined tables.",
    ),
    (
        "What is a KPI?",
        [
            "Any number in a spreadsheet",
            "A database password",
            "A metric tied to an important objective",
            "A chart format",
        ],
        2,
        "A KPI measures progress against a meaningful goal.",
    ),
    (
        "Which chart is generally suitable for comparing categories?",
        ["A crowded 3D pie chart", "A bar chart", "An unlabeled chart", "A random plot"],
        1,
        "Bar charts make comparisons across categories clear.",
    ),
    (
        "What should you do with missing data before analysis?",
        [
            "Always replace it with zero",
            "Always delete the dataset",
            "Ignore it in every case",
            "Investigate the cause and choose an appropriate treatment",
        ],
        3,
        "Missing-data treatment depends on its cause and analytical context.",
    ),
    (
        "What is a primary key?",
        [
            "A field that uniquely identifies a row",
            "A chart label",
            "A duplicate record",
            "A spreadsheet formula",
        ],
        0,
        "A primary key uniquely identifies a record.",
    ),
    (
        "Why validate a dashboard metric against its source?",
        [
            "To avoid documenting it",
            "To increase the number of charts",
            "To confirm definitions, filters, and calculations are consistent",
            "To remove the need for testing",
        ],
        2,
        "Consistent definitions and calculations are essential for reliable reporting.",
    ),
    (
        "What does GROUP BY commonly support in SQL?",
        [
            "Encryption",
            "Aggregation by one or more categories",
            "Automatic removal of every duplicate",
            "Password management",
        ],
        1,
        "GROUP BY enables calculations such as counts and sums per group.",
    ),
    (
        "What is a useful measure of a binary classifier's precision?",
        [
            "All correct predictions divided by all rows",
            "True negatives divided by all rows",
            "Training time divided by dataset size",
            "True positives divided by predicted positives",
        ],
        3,
        "Precision measures the share of positive predictions that are true positives.",
    ),
    (
        "Why document a metric definition?",
        [
            "To make reports longer",
            "To avoid explaining the dashboard",
            "To ensure people interpret and calculate the metric consistently",
            "To replace source-data validation",
        ],
        2,
        "Shared definitions reduce ambiguity across reports and teams.",
    ),
]


ENGINEERING_QUESTIONS = [
    (
        "What is the purpose of a unit test?",
        [
            "To test one small unit of behaviour in isolation",
            "To replace every other test",
            "To deploy directly to production",
            "To measure customer satisfaction only",
        ],
        0,
        "Unit tests check small components against expected behaviour.",
    ),
    (
        "What is the time complexity of binary search on a sorted array?",
        ["O(n)", "O(log n)", "O(n²)", "O(2ⁿ)"],
        1,
        "Binary search halves the remaining search space at each step.",
    ),
    (
        "What should you investigate first when an API returns HTTP 500?",
        [
            "The user's screen brightness",
            "The CSS font size",
            "Server logs and the failing request path",
            "The keyboard layout",
        ],
        2,
        "A 500 response indicates a server-side failure that should be traced.",
    ),
    (
        "Why use version control?",
        [
            "To prevent all bugs automatically",
            "To remove the need for reviews",
            "To guarantee zero conflicts",
            "To track changes and support collaboration and recovery",
        ],
        3,
        "Version control preserves history and supports team workflows.",
    ),
    (
        "What is a useful approach when a bug cannot be reproduced?",
        [
            "Collect steps, environment details, logs, and relevant inputs",
            "Change unrelated code immediately",
            "Delete the issue",
            "Assume the report is false",
        ],
        0,
        "Reproduction evidence helps narrow down the cause.",
    ),
    (
        "What is the main purpose of code review?",
        [
            "To make every implementation identical",
            "To identify issues and improve maintainability and correctness",
            "To eliminate testing",
            "To avoid documenting decisions",
        ],
        1,
        "Review helps detect defects and improve code quality.",
    ),
    (
        "What does an HTTP 404 status usually indicate?",
        [
            "The request succeeded",
            "The server is always offline",
            "The requested resource was not found",
            "The database was necessarily deleted",
        ],
        2,
        "HTTP 404 means the requested resource was not found.",
    ),
    (
        "Why validate user input on the server?",
        [
            "Client-side checks cannot be bypassed",
            "It removes the need for authentication",
            "It guarantees every request is legitimate",
            "Client-side validation can be bypassed or manipulated",
        ],
        3,
        "Server-side validation is required because clients are not trusted.",
    ),
    (
        "What is the purpose of a database index?",
        [
            "To speed up suitable queries, with storage and write costs",
            "To guarantee every query is instant",
            "To encrypt all records",
            "To replace database constraints",
        ],
        0,
        "Indexes can improve lookup performance but consume resources.",
    ),
    (
        "What should a developer do before a risky production change?",
        [
            "Skip testing to save time",
            "Assess risk, test the change, and plan rollback",
            "Disable all logging",
            "Change unrelated services simultaneously",
        ],
        1,
        "Testing and rollback planning reduce deployment risk.",
    ),
]


AI_ML_QUESTIONS = [
    (
        "What is overfitting?",
        [
            "A model has no parameters",
            "A dataset has no rows",
            "A model fits training data closely but generalises poorly",
            "A model always performs equally on every dataset",
        ],
        2,
        "Overfitting captures patterns that do not generalise well.",
    ),
    (
        "What is data leakage?",
        [
            "Using only a training subset",
            "Information that would not be available at prediction time influences training or evaluation",
            "Saving a model checkpoint",
            "Normalising a numeric feature",
        ],
        1,
        "Leakage can make evaluation results misleadingly optimistic.",
    ),
    (
        "Why keep a separate test set?",
        [
            "To estimate performance on unseen data after model selection",
            "To increase training accuracy by definition",
            "To replace validation completely",
            "To remove the need for evaluation metrics",
        ],
        0,
        "A held-out test set helps estimate generalisation.",
    ),
    (
        "When is precision especially important?",
        [
            "When all positive predictions are irrelevant",
            "When only training time matters",
            "When the model has no labels",
            "When false positive predictions are costly",
        ],
        3,
        "Precision is useful when false positives have significant costs.",
    ),
    (
        "What is the purpose of regularisation?",
        [
            "To guarantee perfect accuracy",
            "To discourage overly complex fitting",
            "To add label noise",
            "To remove the target variable in every model",
        ],
        1,
        "Regularisation discourages overly complex models.",
    ),
    (
        "Why can accuracy be misleading for an imbalanced dataset?",
        [
            "Accuracy cannot be calculated",
            "Imbalanced data always means labels are wrong",
            "A model may favour the majority class and still score highly",
            "All models become linear",
        ],
        2,
        "A majority-class prediction can hide poor minority-class performance.",
    ),
    (
        "What does an embedding represent in many AI systems?",
        [
            "A vector representation of an item or its features",
            "A guaranteed causal relationship",
            "A model's deployment password",
            "A database backup schedule",
        ],
        0,
        "Embeddings map items into a numerical vector space.",
    ),
    (
        "Why monitor a model after deployment?",
        [
            "Models never change in production",
            "Monitoring eliminates all bias automatically",
            "It makes testing unnecessary",
            "Data distributions and performance can drift over time",
        ],
        3,
        "Drift can make deployed performance differ from evaluation results.",
    ),
    (
        "What is a validation set commonly used for?",
        [
            "Replacing every training example",
            "Selecting models and tuning settings without using the final test set",
            "Guaranteeing no bias",
            "Eliminating the need for a target variable",
        ],
        1,
        "Validation supports model selection while preserving the test set.",
    ),
    (
        "What is a responsible way to deploy an LLM feature?",
        [
            "Trust every output without review",
            "Expose private user data in logs",
            "Evaluate outputs and add suitable safeguards and monitoring",
            "Skip testing because the model is pretrained",
        ],
        2,
        "Evaluation, privacy controls, and monitoring help manage risks.",
    ),
]


SALES_QUESTIONS = [
    (
        "What is the best first step when qualifying a new lead?",
        [
            "Understand the lead's needs, fit, and buying context",
            "Send the same pitch to everyone",
            "Offer the largest discount immediately",
            "Close without asking questions",
        ],
        0,
        "Qualification helps establish need, fit, and buying potential.",
    ),
    (
        "Which metric measures the share of leads that become customers?",
        [
            "Office attendance",
            "Lead-to-customer conversion rate",
            "Number of internal meetings",
            "Number of slides created",
        ],
        1,
        "Conversion rate measures progress from leads to customers.",
    ),
    (
        "A prospect objects to price. What should you do first?",
        [
            "End the conversation",
            "Promise an unsupported discount",
            "Understand the concern and relate value to the prospect's needs",
            "Ignore the objection",
        ],
        2,
        "Clarify the concern before responding with relevant value.",
    ),
    (
        "What makes a customer relationship more sustainable?",
        [
            "Pressure tactics",
            "Unrealistic promises",
            "Avoiding follow-up",
            "Reliable follow-up and delivered value",
        ],
        3,
        "Trust depends on consistent delivery and communication.",
    ),
    (
        "What should a useful CRM record contain?",
        [
            "Relevant interactions, deal status, and next steps",
            "Only guesses",
            "Unverified promises",
            "Only a contact name",
        ],
        0,
        "Accurate records support coordinated follow-up.",
    ),
    (
        "What is a sensible response when a sales opportunity stalls?",
        [
            "Assume it is won",
            "Clarify blockers and agree on a dated next action",
            "Change the close date repeatedly without evidence",
            "Stop communicating without explanation",
        ],
        1,
        "A concrete next step clarifies ownership and timing.",
    ),
    (
        "How should you respond to a competitor comparison?",
        [
            "Make claims without evidence",
            "Criticise the prospect",
            "Compare relevant, verifiable value and fit",
            "Avoid the question entirely",
        ],
        2,
        "Evidence-based differentiation is more credible.",
    ),
    (
        "What is a useful measure of sales forecast quality?",
        [
            "Number of emails sent alone",
            "Number of calendar events",
            "Length of sales presentations",
            "Forecast accuracy compared with actual outcomes",
        ],
        3,
        "Forecast accuracy compares predictions with results.",
    ),
    (
        "How should a discovery call be prepared?",
        [
            "Research the prospect and prepare relevant questions",
            "Assume the prospect's budget",
            "Talk only about features",
            "Use no agenda or goal",
        ],
        0,
        "Preparation helps uncover needs and tailor the conversation.",
    ),
    (
        "What is a sensible way to qualify a deal?",
        [
            "Assume every lead will buy",
            "Assess need, fit, decision process, and timing",
            "Ignore buying authority",
            "Use only the number of emails exchanged",
        ],
        1,
        "Qualification uses evidence about the opportunity.",
    ),
]


def get_fallback_questions(
    job_description: str,
    role: str | None = None,
) -> tuple[list[dict], str]:
    """
    Return fallback questions and the role category used.

    These are generic role-family questions, not claimed to be
    personalised to the exact JD.
    """
    jd = (job_description or "").lower()
    selected_role = role or infer_fallback_role(job_description)

    if any(term in jd for term in [
        "sales", "business development", "lead generation",
        "account executive", "prospecting", "sales executive"
    ]):
        return _questions(SALES_QUESTIONS), selected_role

    if any(term in jd for term in [
        "machine learning", "artificial intelligence", "generative ai",
        "llm", "data scientist", "model training", "ml engineer"
    ]):
        return _questions(AI_ML_QUESTIONS), selected_role

    if any(term in jd for term in [
        "data analyst", "power bi", "tableau", "sql", "dashboard",
        "data visualization", "business intelligence", "business analyst",
        "requirements gathering", "process mapping", "uat"
    ]):
        return _questions(ANALYTICS_QUESTIONS), selected_role

    if any(term in jd for term in [
        "developer", "software engineer", "software development",
        "frontend", "front-end", "backend", "back-end", "full-stack",
        "full stack", "devops", "qa engineer", "test automation",
        "programming", "coding", "api"
    ]):
        return _questions(ENGINEERING_QUESTIONS), selected_role

    # Includes roles for which a dedicated fallback category is not available.
    return _questions(GENERAL_QUESTIONS), selected_role
