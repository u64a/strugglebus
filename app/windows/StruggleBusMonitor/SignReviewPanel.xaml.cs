using System.Windows;

namespace StruggleBusMonitor;

/// <summary>The review panel's controls. What it shows and when comes from <see cref="SignReview"/>; the window answers its buttons.</summary>
public partial class SignReviewPanel
{
    public SignReviewPanel()
    {
        InitializeComponent();
        ContinueButton.Content = SignReview.ContinueLabel;
        CancelButton.Content = SignReview.CancelLabel;
        CloseButton.Content = SignReview.CloseLabel;
    }

    /// <summary>Puts one state of the review on screen, and the keyboard on Cancel while it asks and on Close once it has ended.</summary>
    internal void Show(ReviewView view)
    {
        Visibility = Shown(view.IsOpen);
        if (view.Change is { } change)
        {
            CaptionText.Text = change.Caption;
            TargetText.Text = change.Target;
            ActionText.Text = change.Action;
            EffectText.Text = change.Effect;
            DetailsBox.Text = change.Details;
        }
        StatusText.Text = view.Status;
        StatusBox.Visibility = Shown(view.Status.Length > 0);
        ContinueButton.Visibility = CancelButton.Visibility = Shown(view.Asks);
        CloseButton.Visibility = Shown(view.Ended);
        // A panel that has just appeared is not laid out yet, and a control not laid out cannot take the keyboard.
        if (view.IsOpen) UpdateLayout();
        if (view.Asks) CancelButton.Focus();
        else if (view.Ended) CloseButton.Focus();
    }

    private static Visibility Shown(bool shown) => shown ? Visibility.Visible : Visibility.Collapsed;
}
