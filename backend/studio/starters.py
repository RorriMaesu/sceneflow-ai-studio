"""Bundled starter scenes, created in the same transaction as their project."""

HALLOWEEN = (
    ('Homer’s Worst Nightmare', 'Homer nervously holds a glowing jack-o-lantern as red eyes blink behind him'),
    ('Bart’s Chainsaw Prank', 'Bart reveals a theatrical toy chainsaw with a mischievous grin'),
    ('Maggie’s Demonic Transformation', 'Maggie’s innocent expression changes into a playful supernatural glow'),
    ('Mr. Burns the Vampire', 'Mr. Burns slowly opens his cape beneath a violet moon'),
    ('Groundskeeper Willie’s Nightmare', 'Willie watches a shadow move behind a crooked garden fence'),
    ('Homer’s Possessed Donut', 'A floating donut glows as Homer stares in comic disbelief'),
    ('Marge’s Witchcraft', 'Marge stirs a gently bubbling cauldron with green candlelight'),
    ('Lisa’s Skeleton Xylophone', 'Lisa plays a little skeleton xylophone as its bones softly glow'),
)


def add_halloween(store, project_id):
    for title, description in HALLOWEEN:
        store.add_scene(project_id, title, {
            "summary": description, "duration": 5,
            "image_prompt": f'A polished two-dimensional cartoon Halloween starting frame. {description}. Dark theatrical background, clean bold outlines, expressive composition, space around the character. No text.',
            "video_prompt": f'Preserve the exact starting artwork and character design. {description}. Subtle breathing, one clear readable motion, candlelight flicker. Locked camera, no cuts.',
        })
