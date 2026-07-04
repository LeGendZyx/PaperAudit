from .grim import grim_check, scan_text_for_grim
from .image_dup import find_copy_move, find_duplicate_pairs, scan_images
from .pvalues import check_test, extract_stat_tests, recompute_p, scan_text_for_pvalues
from .references import check_references, doi_exists, extract_dois, retraction_notices

__all__ = [
    "grim_check",
    "scan_text_for_grim",
    "find_copy_move",
    "find_duplicate_pairs",
    "scan_images",
    "check_test",
    "extract_stat_tests",
    "recompute_p",
    "scan_text_for_pvalues",
    "check_references",
    "doi_exists",
    "extract_dois",
    "retraction_notices",
]
