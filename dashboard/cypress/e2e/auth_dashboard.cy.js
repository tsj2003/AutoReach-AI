describe("login page", () => {
  it("clears stale tokens and does not offer a fabricated demo account", () => {
    cy.visit("/login", {
      onBeforeLoad(win) {
        win.localStorage.setItem("autoreach_access_token", "stale-token");
        win.localStorage.setItem("autoreach_refresh_token", "stale-refresh");
      },
    });

    cy.contains("Welcome back").should("be.visible");
    cy.contains("Session expired").should("not.exist");
    cy.contains("button", "Use demo account").should("not.exist");
    cy.contains("button", "Sign in").should("be.visible");
    cy.get('input[type="email"]').should("have.attr", "placeholder", "you@company.com");
    cy.window().its("localStorage.autoreach_access_token").should("not.exist");
  });
});
