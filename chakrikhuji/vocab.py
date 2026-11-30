"""Vocabulary used to understand a CV without any paid AI service.

TITLES   - job titles to look for in the CV text.
FAMILIES - if 2+ of a family's signal words appear in the CV, its titles are searched too.
SKILLS   - extra tools/skills counted when scoring how well a job matches the CV.
You can extend any list; matching is case-insensitive and whole-word.
"""

TITLES = [
    # software / IT
    "software engineer", "software developer", "web developer", "frontend developer", "backend developer",
    "fullstack developer", "mobile app developer", "android developer", "ios developer", "flutter developer",
    "react developer", "python developer", "java developer", "php developer", "laravel developer",
    "wordpress developer", "shopify developer", "dotnet developer", "nodejs developer", "devops engineer",
    "cloud engineer", "site reliability engineer", "data engineer", "data scientist", "data analyst",
    "business analyst", "machine learning engineer", "ai engineer", "qa engineer", "software tester",
    "test engineer", "qa analyst", "automation engineer", "test automation engineer", "game developer",
    "ui ux designer", "ux designer", "ui designer", "product designer", "product manager", "project manager",
    "scrum master", "it support", "it officer", "it executive", "technical support engineer",
    "system administrator", "network engineer", "database administrator", "security analyst",
    "cybersecurity analyst", "technical writer", "prompt engineer", "ai trainer", "data annotator",
    # design / built environment / creative
    "graphic designer", "visual designer", "motion graphics designer", "motion designer", "video editor",
    "animator", "3d artist", "3d visualizer", "3d visualiser", "3d modeler", "architectural visualizer",
    "photographer", "content creator", "architect", "architectural designer", "junior architect",
    "architectural draftsman", "architectural drafter", "cad drafter", "cad designer", "autocad drafter",
    "draftsman", "interior designer", "landscape architect", "urban planner", "urban designer", "town planner",
    "bim modeler", "bim coordinator", "revit modeler",
    # engineering
    "civil engineer", "structural engineer", "site engineer", "mechanical engineer", "electrical engineer",
    "quantity surveyor", "estimator", "planning engineer",
    # admin / operations / development sector
    "virtual assistant", "executive assistant", "administrative assistant", "admin officer", "admin executive",
    "office assistant", "office manager", "data entry operator", "data entry clerk", "data entry specialist",
    "receptionist", "front desk officer", "personal assistant", "operations executive", "operations manager",
    "operations coordinator", "project coordinator", "program coordinator", "program officer",
    "program associate", "project officer", "project assistant", "field officer", "monitoring evaluation officer",
    "research assistant", "research associate", "research officer", "research analyst", "consultant",
    "communications officer", "grant writer", "proposal writer",
    # customer facing
    "customer service representative", "customer support representative", "customer support specialist",
    "customer success manager", "customer service executive", "customer support executive",
    "call center agent", "chat support agent", "technical support representative", "help desk",
    # finance
    "accountant", "accounts officer", "accounts executive", "bookkeeper", "financial analyst", "finance officer",
    "auditor", "audit associate", "tax consultant", "payroll specialist", "accounts payable specialist",
    "billing specialist",
    # HR
    "hr executive", "hr officer", "human resources officer", "recruiter", "talent acquisition specialist",
    "hr generalist", "hr assistant",
    # marketing / sales
    "digital marketing executive", "digital marketing specialist", "digital marketer", "marketing executive",
    "marketing manager", "social media manager", "social media executive", "seo specialist", "seo executive",
    "content writer", "copywriter", "content marketer", "email marketing specialist", "ppc specialist",
    "sales executive", "sales representative", "business development executive",
    "business development manager", "account manager", "lead generation specialist", "telesales executive",
    "merchandiser",
    # writing / education
    "editor", "proofreader", "translator", "transcriptionist", "teacher", "lecturer", "tutor", "online tutor",
    "instructor", "teaching assistant", "curriculum developer", "instructional designer",
    # health
    "nurse", "pharmacist", "medical officer", "medical coder", "medical scribe", "public health specialist",
    # other
    "supply chain executive", "procurement officer", "logistics coordinator", "store keeper", "cashier",
    "librarian", "library assistant", "community manager", "content moderator",
]

# signal words -> titles to also search
FAMILIES = {
    "qa": (["selenium", "test case", "manual testing", "automation testing", "jira", "postman", "cypress",
            "playwright", "regression testing", "bug tracking", "test plan", "api testing", "jmeter", "appium",
            "sdlc", "stlc", "uat", "a/b testing", "smoke testing", "sanity testing", "cross-browser testing",
            "bug reporting", "defect reporting", "test scenarios", "testrail", "katalon", "sqa"],
           ["QA Engineer", "Software Tester", "QA Analyst", "Test Engineer"]),
    "software": (["python", "javascript", "typescript", "react", "django", "nodejs", "java", "csharp", "php",
                  "laravel", "spring boot", "rest api", "git", "html", "css", "vue", "angular", "golang"],
                 ["Software Engineer", "Web Developer"]),
    "mobile": (["flutter", "android", "kotlin", "swift", "react native", "dart"], ["Mobile App Developer"]),
    "devops": (["aws", "docker", "kubernetes", "ci/cd", "terraform", "linux", "azure", "gcp"], ["DevOps Engineer"]),
    "data": (["power bi", "tableau", "sql", "data analysis", "pandas", "statistics", "spss", "stata",
              "data visualization", "looker", "advanced excel"], ["Data Analyst"]),
    "design": (["photoshop", "illustrator", "indesign", "canva", "coreldraw", "branding", "after effects",
                "premiere pro"], ["Graphic Designer"]),
    "uiux": (["figma", "adobe xd", "wireframe", "prototyping", "user research", "usability"], ["UI UX Designer"]),
    "architecture": (["autocad", "revit", "sketchup", "lumion", "rhino", "3ds max", "v-ray", "vray", "archicad",
                      "enscape", "twinmotion", "architectural"],
                     ["Architectural Designer", "Architect", "CAD Drafter", "3D Visualizer"]),
    "urban": (["urban planning", "urban design", "gis", "arcgis", "qgis", "spatial mapping", "master plan",
               "land use"], ["Urban Planner", "GIS Analyst"]),
    "civil": (["etabs", "staad", "structural design", "boq", "estimation", "construction", "civil engineering"],
              ["Civil Engineer", "Quantity Surveyor"]),
    "accounting": (["bookkeeping", "quickbooks", "xero", "tally", "accounts payable", "accounts receivable",
                    "reconciliation", "ifrs", "vat", "general ledger", "financial statements"],
                   ["Accountant", "Bookkeeper"]),
    "support": (["customer service", "customer support", "zendesk", "freshdesk", "call center", "chat support",
                 "crm", "intercom", "ticketing"],
                ["Customer Support Representative", "Customer Service Representative", "Chat Support Agent",
                 "Customer Success Specialist", "Customer Experience Specialist", "Technical Support Representative"]),
    "admin": (["data entry", "typing", "virtual assistant", "administrative", "scheduling", "calendar management",
               "google workspace", "ms office", "microsoft office"],
              ["Virtual Assistant", "Data Entry Specialist", "Administrative Assistant"]),
    "marketing": (["seo", "social media", "content writing", "google ads", "facebook ads", "meta ads",
                   "digital marketing", "copywriting", "email marketing", "google analytics", "mailchimp"],
                  ["Digital Marketing Specialist", "Content Writer", "Social Media Manager"]),
    "research": (["fgd", "focus group", "survey", "kii", "key informant", "qualitative", "quantitative",
                  "literature review", "field assessment", "data collection", "research"],
                 ["Research Assistant", "Research Associate"]),
    "development": (["ngo", "proposal writing", "grant writing", "monitoring evaluation", "logframe",
                     "donor", "undp", "unicef", "community", "humanitarian", "wash", "climate"],
                    ["Program Officer", "Monitoring Evaluation Officer", "Project Coordinator"]),
    "hr": (["recruitment", "payroll", "onboarding", "hris", "talent acquisition", "employee relations"],
           ["HR Executive", "Recruiter"]),
    "writing": (["proofreading", "editing", "technical writing", "translation", "transcription", "publication"],
                ["Editor", "Proofreader", "Content Writer"]),
    "teaching": (["teaching", "tutoring", "lesson planning", "curriculum", "ielts", "classroom"],
                 ["Teacher", "Online Tutor"]),
    "sales": (["sales", "lead generation", "b2b", "cold calling", "business development", "negotiation"],
              ["Sales Executive", "Business Development Executive", "Lead Generation Specialist"]),
}

SKILLS = [
    "excel", "word", "powerpoint", "google sheets", "notion", "trello", "asana", "slack", "salesforce", "hubspot",
    "sap", "erp", "wordpress", "shopify", "woocommerce", "elementor", "html", "css", "bootstrap", "tailwind",
    "next.js", "express", "mongodb", "mysql", "postgresql", "firebase", "graphql", "redis", "tensorflow",
    "pytorch", "scikit-learn", "machine learning", "nlp", "llm", "chatgpt", "r", "matlab", "solidworks",
    "catia", "blender", "maya", "unity", "unreal", "lightroom", "davinci resolve", "final cut", "inventor",
    "ms project", "primavera", "project management", "agile", "scrum", "kanban", "bangla", "english",
    "report writing", "presentation", "documentation", "proofread", "illustration", "3d modeling",
    "rendering", "technical drawings", "design development", "construction drawings", "site supervision",
    "stakeholder", "workshop", "facilitation",
]

# generic words ignored when reading a CV "Skills" section
SOFT_SKILLS = {
    "communication", "teamwork", "team work", "leadership", "hardworking", "hard working", "problem solving",
    "time management", "creativity", "adaptability", "critical thinking", "punctual", "honest", "motivated",
    "team player", "interpersonal skills", "communication skills", "self motivated", "quick learner",
    "attention to detail", "multitasking", "work ethic", "flexibility", "dedication", "skills", "others",
}

# category labels / vague words inside a CV skills list that would match almost any job
SKILL_NOISE = {
    "functional", "integration", "smoke", "responsive", "regression", "sanity", "concepts", "programming",
    "framework", "frameworks", "tools", "languages", "language", "others", "front-end", "frontend", "back-end",
    "backend", "database", "databases", "mobile app", "web", "testing", "test documentation", "software",
    "technical", "technical skills", "soft skills", "platforms", "os", "operating systems", "design", "office",
}

HEADINGS = {
    "summary", "profile", "professional summary", "career objective", "objective", "about me", "skills",
    "technical skills", "key skills", "core competencies", "software skills", "computer skills", "tools",
    "experience", "work experience", "professional experience", "employment history", "education",
    "academic qualification", "academic qualifications", "projects", "research works", "research",
    "publications", "books", "certifications", "certificates", "training", "trainings", "languages",
    "language proficiency", "references", "reference", "achievements", "awards", "extracurricular activities",
    "volunteer experience", "interests", "hobbies", "personal information", "personal details", "contact",
}

BD_PLACES = [
    "bangladesh", "dhaka", "chittagong", "chattogram", "sylhet", "khulna", "rajshahi", "barisal", "barishal",
    "rangpur", "mymensingh", "comilla", "cumilla", "gazipur", "narayanganj", "savar", "cox's bazar",
    "coxs bazar", "bogura", "bogra", "jessore", "jashore", "noakhali", "tangail", "dinajpur", "kushtia",
    "faridpur", "feni", "ashulia", "tongi", "gulshan", "banani", "dhanmondi", "uttara", "mirpur", "motijheel",
    "mohakhali", "tejgaon", "badda",
]

# remote location words that include someone based in Bangladesh
OPEN_REGIONS = [
    "worldwide", "anywhere", "global", "globally", "international", "asia", "south asia", "apac",
    "asia pacific", "asia-pacific", "gmt+6", "utc+6", "gmt +6", "utc +6", "all countries", "any location",
    "any country", "work from anywhere",
]

# phrases in a description that rule out a candidate in Bangladesh
RESTRICTIVE_PHRASES = [
    "must be located in the us", "must be located in the united states", "must reside in the us",
    "must reside in the united states", "must be based in the us", "must be based in the united states",
    "us-based candidates", "u.s.-based", "us based only", "based in the us only", "usa only", "us only",
    "authorized to work in the united states", "authorized to work in the us", "eligible to work in the us",
    "us citizens only", "must be a us citizen", "u.s. citizenship", "security clearance",
    "right to work in the uk", "eligible to work in the uk", "uk only", "must be based in the uk",
    "must be based in europe", "eu-based", "eu only", "europe only", "must be located in europe",
    "canada only", "must be located in canada", "eligible to work in canada", "latam only",
    "must be located in latin america", "must be based in latin america", "australia only",
    "must be based in australia", "must be located in australia", "philippines only", "india only",
    "must be based in india",
]

EXPIRED_MARKERS = [
    "this job has expired", "job has expired", "this job is no longer available", "job is no longer available",
    "no longer accepting applications", "not accepting applications", "this position has been filled",
    "position has been filled", "this job is closed", "this job has been closed", "job posting has expired",
    "this posting has expired", "this listing has expired", "position is no longer available",
    "the job you are looking for is no longer", "this job post is closed", "applications are closed",
    "applications have closed", "this vacancy has expired", "vacancy is closed", "job no longer exists",
    "this job has been filled", "this role has been filled", "this position is closed",
    "the position you are looking for is no longer",
]
