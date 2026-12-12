import os

DB_PATH = os.getenv("SCOUT_DB", "scouting.db")
INTERVAL_MIN = int(os.getenv("SCOUT_INTERVAL_MIN", "0"))
NOTIFY_THRESHOLD = int(os.getenv("NOTIFY_THRESHOLD", "75"))

# Services NeoForge offers -> search terms. Edit freely or via /api/profile.
CATEGORIES = {
    "CAD/BIM": ["BIM modelling", "CAD drafting", "Scan to BIM"],
    "Revit": ["Revit developer", "Revit plugin", "Dynamo automation"],
    "SketchUp": ["SketchUp developer", "SketchUp extension"],
    "LiDAR / 3D": ["LiDAR processing", "3D reconstruction", "point cloud"],
    "Computer vision": ["computer vision developer", "object detection", "CCTV analytics"],
    "ANPR": ["ANPR", "automatic number plate recognition", "licence plate recognition"],
    "Business software": ["custom CRM development", "ERP development", "workflow automation"],
}
MARKETS = ["USA", "UK", "Europe"]

# Phrases that signal someone actively wants to buy / hire.
INTENT_PHRASES = [
    "looking for", "need a developer", "seeking", "hiring", "request for proposal",
    "rfp", "tender", "we need", "recommend a", "anyone know", "quote for",
    "outsourc", "freelance", "contractor", "proposal",
]
