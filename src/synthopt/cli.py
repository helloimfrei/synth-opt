import argparse
from .device import DeviceOptimizer
import os
import pyfiglet

def optimize_device(args):
    opt = DeviceOptimizer(
        device_name=args.device,
        track_name=args.track,
        state_file=args.state_file,
        no_restore=args.no_restore
    )
    if len(opt.params) == 0:
        raw_param_names = ", ".join(opt.raw_params) if opt.raw_params else "none"
        print(
            f"No optimizable parameters found for device: {args.device}. "
            f"AbletonOSC reported these parameters: {raw_param_names}. "
            "Configure the parameters you want to optimize in Live and try again."
        )
        return
    print(f"Starting optimization session for device: {args.device}")
    print("Press Ctrl+C to quit.\n")

    try:
        while True:
            os.system('clear')
            print(pyfiglet.figlet_format("SYNTH OPT"))
            # Ask the optimizer for the next parameters
            proposal = opt.ask()
            print("Proposed parameters:")
            for k, v in proposal.items():
                print(f"{k}: {v}")

            # Apply them to Live
            opt.set_params(proposal)
            opt.push_params()
            print("Parameters pushed to Live.\n")

            # Ask the user for feedback
            score = input("How do you like the sound? (0-10, or 'q' to quit): ")
            if score.lower().startswith("q"):
                print("Exiting session.")
                break
            if score == "":
                score = 0

            try:
                score_val = float(score)
            except ValueError:
                print("Invalid score. Please enter a number or 'q' to quit.")
                continue

            # Tell optimizer the result
            opt.tell(score_val)
            print(f"Recorded score: {score_val}\n")

    except KeyboardInterrupt:
        print("\nSession interrupted. Goodbye!")

def main():
    parser = argparse.ArgumentParser(
        prog="synth-opt",
        description="Interactive Bayesian optimization for Live device params",
    )
    # create subcommands
    subparsers = parser.add_subparsers(dest="command", required=True)

    # --- optimize subcommand ---
    p_opt = subparsers.add_parser(
        "optimize",
        help="Run an interactive optimization session"
    )
    p_opt.add_argument("--device", required=True, help="Device name (substring match)")
    p_opt.add_argument("--track", help="Track name (exact match)")
    p_opt.add_argument(
        "--state-file",
        help="Path to optimizer state file (pickle)",
        default="saved_state/optimizer_state.pkl",
    )
    p_opt.add_argument(
        "--no-restore",
        action="store_true",
        help="Do not restore optimizer state from file. Deletes state file and saved parameters!",
    )
    p_opt.set_defaults(func=optimize_device)

    args = parser.parse_args()
    args.func(args)
