using System.Windows;
using System.Windows.Controls;

namespace StruggleBusMonitor;

/// <summary>
/// The review panel in the window, for every signed change: it asks, waits while Windows asks for
/// the security key and Windows Hello, then says how it ended. A flow asks with
/// <see cref="ReviewAsync"/> where it used to ask with a message box; nothing else about the flow
/// changes. The run that asked is the run whose end the panel reports.
/// </summary>
public partial class MainWindow
{
    private readonly SignReview _review = new();
    private readonly AsyncLocal<object?> _busyRun = new();
    private TaskCompletionSource<bool>? _reviewAnswer;
    private object? _reviewRun;
    private string? _reviewResult;

    /// <summary>Raised once the panel is asking. Tests answer it here as an operator would.</summary>
    internal event EventHandler? ReviewAsked;

    /// <summary>Raised once the panel shows how a change ended, before anyone has closed it.</summary>
    internal event EventHandler? ReviewEnded;

    internal SignReview Review => _review;

    private void InitializeSignReview()
    {
        SignReviewPanel.ContinueButton.Click += (_, _) => AnswerReview(true);
        SignReviewPanel.CancelButton.Click += (_, _) => AnswerReview(false);
        SignReviewPanel.CloseButton.Click += (_, _) => CloseReview();
    }

    /// <summary>
    /// Puts one state of the review on screen. While the panel shows, everything else in the window is
    /// disabled, as a message box would leave it: nothing behind the panel can take the keyboard or act.
    /// </summary>
    private void ShowReview(ReviewView view)
    {
        foreach (UIElement behind in ((Panel)SignReviewPanel.Parent).Children)
            if (behind != SignReviewPanel) behind.IsEnabled = !view.IsOpen;
        SignReviewPanel.Show(view);
        if (view.Ended) ReviewEnded?.Invoke(this, EventArgs.Empty);
    }

    /// <summary>Shows the change and waits for Continue or Cancel. True on Continue.</summary>
    private Task<bool> ReviewAsync(SignedChange change)
    {
        _reviewAnswer?.TrySetResult(false);
        var answer = _reviewAnswer = new TaskCompletionSource<bool>();
        _reviewRun = _busyRun.Value;
        _reviewResult = null;
        ShowReview(_review.Ask(change));
        ReviewAsked?.Invoke(this, EventArgs.Empty);
        return answer.Task;
    }

    internal void AnswerReview(bool go)
    {
        if (!_review.View.Asks) return;
        ShowReview(_review.Answer(go));
        var answer = _reviewAnswer;
        _reviewAnswer = null;
        answer?.TrySetResult(go);
    }

    internal void CloseReview()
    {
        if (_review.View.Ended) ShowReview(_review.Close());
    }

    /// <summary>Esc on the panel: Cancel while it asks, Close once it has ended. False when the panel had nothing to do with it.</summary>
    private bool EscapeReview()
    {
        switch (_review.EscapeAnswer())
        {
            case false: AnswerReview(false); return true;
            case true: CloseReview(); return true;
            default: return _review.IsWaiting;
        }
    }

    /// <summary>A flow's own words for what it did, said again in the panel when the run ends.</summary>
    private void NoteReviewResult(string text)
    {
        if (_review.IsWaiting) _reviewResult = text;
    }

    /// <summary>Windows Hello is about to ask: the panel says so while it waits.</summary>
    private void ReviewHello()
    {
        if (_review.IsWaiting) ShowReview(_review.Hello());
    }

    /// <summary>The run that asked has ended, well or not: the panel says how, if it was waiting for it.</summary>
    private void EndReview(object run, Exception? error)
    {
        if (!ReferenceEquals(run, _reviewRun)) return;
        _reviewRun = null;
        FailOrFinishReview(error);
    }

    /// <summary>Ends a waiting review now, for a flow that turns a failure into words instead of throwing it.</summary>
    private void FailOrFinishReview(Exception? error)
    {
        if (!_review.IsWaiting) return;
        ShowReview(error is null ? _review.Finish(_reviewResult) : _review.Fail(error));
    }
}
