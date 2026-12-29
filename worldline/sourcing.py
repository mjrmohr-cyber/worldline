"""SOURCING: how many outlets a story needs.

One reputable outlet is enough if the post names it. Anything about deaths, attacks, crime, health, elections or
accusations needs two. Claude judges that when it rates the stories, and these words are a second, dumb lock:
if any of them appears in the reports or in the finished text, two outlets are needed whatever Claude thought.
They err on the strict side.
"""
from __future__ import annotations

import re

STRICT_KINDS = {"conflict", "disaster", "health", "individual_crime_or_court"}
# Deaths, attacks, war and disasters.
_HARM = r"""
  kill\w*|dead|deadly|deaths?|die[sd]?|dying|fatal\w*|bodies|murder\w*|homicide|manslaughter|suicides?|casualt\w*|victims?|mourn\w*|funeral
 |attack\w*|assault\w*|shoot\w*|shot|gun\w*|stab\w*|bomb\w*|blasts?|explo(?:sion|sions|sive|sives|ded|des)|missiles?|drones?|air\s?strikes?|strikes?\son
 |war|wars|warfare|troops|militar\w*|army|soldiers?|militants?|rebels?|hostages?|terror\w*|genocid\w*|ceasefire|invasion|invade\w*
 |injur\w*|wounded|crash\w*|collaps\w*|earthquakes?|quakes?|floods?|flooding|wildfires?|hurricanes?|cyclones?|typhoons?|landslides?|disasters?|missing|rescue\w*|crush
"""
# Crime, accusations, health and elections.
_OTHER = r"""
 |crim(?:e|es|inal|inals|inally)|arrest\w*|detain\w*|police|prosecut\w*|charged\swith|charges\sagainst|criminal\scharges|convict\w*|guilty|sentenced?|jail\w*|prison\w*|trial|trials|courts?|judges?|lawsuits?|sue[sd]?|suing
 |fraud\w*|theft|thieves|stole|stolen|robbery|smuggl\w*|traffick\w*|hack(?:ed|ers?|ing)
 |rape\w*|sexual\w*|abus\w*|harass\w*|accus\w*|alleg\w*|den(?:y|ies|ied)|scandal\w*|corrupt\w*|brib\w*|misconduct|investigat\w*|probe\sinto|plagiari\w*|racis\w*
 |health\w*|disease\w*|virus\w*|viral\sinfection|vaccin\w*|cancer\w*|tumou?rs?|medic\w*|drugs?|patients?|doctors?|hospital\w*|outbreaks?|epidemic\w*|pandemic\w*|infect\w*|diabet\w*|obes\w*|dementia|alzheimer\w*|therap\w*|surger\w*|clinical|diet\w*|symptoms?|pregnan\w*|abortion\w*
 |election\w*|elected|electoral|electorate|vot(?:e|es|ed|er|ers|ing)|ballots?|polls?|polling|referendum\w*|candidates?|presidential
"""
_harm, _words = (re.compile(rf"\b(?:{w})\b", re.I | re.X) for w in (_HARM, _HARM + _OTHER))



def strict_words(text: str) -> list[str]:
    return sorted({m.group().lower() for m in _words.finditer(text)})


def needs_two(text: str) -> bool:
    return bool(_words.search(text))


def is_harm(text: str) -> bool:
    """Deaths, attacks, war or disasters."""
    return bool(_harm.search(text))
