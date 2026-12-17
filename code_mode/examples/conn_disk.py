"""Submit once via operation_script_exec with --trusted-python. Creates a new unsaved Part."""
import math

radius = float(args.get("radius_mm", 36))
height = float(args.get("height_mm", 12))
bore = float(args.get("bore_diameter_mm", 18))
disk = cad.make_disk(radius, height, bore)
expected = math.pi * (radius**2 - (bore/2)**2) * height
assert math.isclose(disk["volume_mm3"], expected, rel_tol=1e-8, abs_tol=.001)
result = disk
