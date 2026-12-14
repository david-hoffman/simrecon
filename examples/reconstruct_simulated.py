"""Reconstruct the installed noiseless simulation using the full public workflow.

Run with `uv run --locked python examples/reconstruct_simulated.py`.
"""

from simrecon import WorkflowReconstruction, reconstruct_workflow
from simrecon.demo import check_recovery, load_example


def reconstruct_simulated() -> WorkflowReconstruction:
    """Reconstruct the matched synthetic counts using their declared settings."""
    specimen, settings, _, _ = load_example()
    return reconstruct_workflow(specimen, **settings)


def main() -> None:
    """Check the signed reconstruction and print its shape, sampling and error."""
    result = reconstruct_simulated()
    image = result.image
    error = check_recovery(image)

    dx_um = result.x_um[1] - result.x_um[0]
    dy_um = result.y_um[1] - result.y_um[0]
    dz_um = result.z_um[1] - result.z_um[0]
    print(f"Synthetic signed image shape (time, z, y, x) = {image.shape}")
    print(f"Output pitches (x, y, z) = ({dx_um:g}, {dy_um:g}, {dz_um:g}) µm")
    print(f"Intensity range = [{image.min():.6g}, {image.max():.6g}] {result.intensity_unit}")
    print(f"Relative L2 error vs independent truth = {error:.3%}")


if __name__ == "__main__":
    main()
